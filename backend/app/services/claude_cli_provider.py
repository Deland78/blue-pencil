"""Claude CLI Provider — shells out to `claude -p` for LLM calls.

Mirrors the pattern from picoclaw's claude_cli_provider.go but in Python.
Uses subprocess to call the Claude Code CLI in print mode with JSON output.

Session handling:
    The first call to a session uses ``--session-id <uuid>`` to create it.
    Subsequent calls to the *same* session must use ``--resume <uuid>``
    instead.  Callers control this via the ``resume`` parameter on
    ``chat()`` / ``_build_args()``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

import psutil

from app.services import cancellation
from app.services.cancellation import JobCanceled

logger = logging.getLogger(__name__)

# How often a running CLI call looks for the writer's Cancel.
_CANCEL_POLL_SECONDS = 0.5


def _kill_tree(process: subprocess.Popen) -> None:
    """Kill the CLI and everything it started, then reap it. Killing only the
    parent can leave a child doing (and billing) the work."""
    with contextlib.suppress(psutil.NoSuchProcess):
        for child in psutil.Process(process.pid).children(recursive=True):
            with contextlib.suppress(psutil.NoSuchProcess):
                child.kill()
    process.kill()
    process.communicate()

# CP-1252 byte → Unicode char mapping for bytes 0x80–0x9F (the range where
# CP-1252 diverges from ISO-8859-1).  Used to reverse UTF-8→CP-1252 mojibake.
_CP1252_EXTRAS: dict[int, str] = {
    0x80: "\u20ac", 0x82: "\u201a", 0x83: "\u0192", 0x84: "\u201e",
    0x85: "\u2026", 0x86: "\u2020", 0x87: "\u2021", 0x88: "\u02c6",
    0x89: "\u2030", 0x8a: "\u0160", 0x8b: "\u2039", 0x8c: "\u0152",
    0x8e: "\u017d", 0x91: "\u2018", 0x92: "\u2019", 0x93: "\u201c",
    0x94: "\u201d", 0x95: "\u2022", 0x96: "\u2013", 0x97: "\u2014",
    0x98: "\u02dc", 0x99: "\u2122", 0x9a: "\u0161", 0x9b: "\u203a",
    0x9c: "\u0153", 0x9e: "\u017e", 0x9f: "\u0178",
}
# Reverse: Unicode char → CP-1252 byte value
_CHAR_TO_CP1252: dict[str, int] = {ch: b for b, ch in _CP1252_EXTRAS.items()}
# Also include Latin-1 passthrough (0x00–0xFF except the 0x80–0x9F gap)
for _b in range(0x100):
    _ch = chr(_b)
    if _ch not in _CHAR_TO_CP1252:
        _CHAR_TO_CP1252[_ch] = _b


def repair_mojibake(text: str) -> str:
    """Repair UTF-8 text that was decoded as CP-1252 (Windows-1252).

    Scans for sequences of characters that look like CP-1252 misinterpretation
    of UTF-8 multi-byte sequences, and reverses the damage.  Safe on clean
    text — characters that don't form valid UTF-8 after reversal are left alone.
    """
    if not text:
        return text

    chars = list(text)
    result: list[str] = []
    i = 0
    n = len(chars)
    changed = False

    while i < n:
        c = chars[i]
        cp_byte = _CHAR_TO_CP1252.get(c)

        # Check for UTF-8 lead byte (0xC0–0xF4)
        if cp_byte is not None and 0xC0 <= cp_byte <= 0xF4:
            if 0xC0 <= cp_byte <= 0xDF:
                seq_len = 2
            elif 0xE0 <= cp_byte <= 0xEF:
                seq_len = 3
            else:
                seq_len = 4

            if i + seq_len <= n:
                raw_bytes = []
                valid = True
                for j in range(seq_len):
                    b = _CHAR_TO_CP1252.get(chars[i + j])
                    if b is None:
                        valid = False
                        break
                    if j > 0 and not (0x80 <= b <= 0xBF):
                        valid = False
                        break
                    raw_bytes.append(b)

                if valid:
                    try:
                        decoded = bytes(raw_bytes).decode("utf-8")
                        result.append(decoded)
                        i += seq_len
                        changed = True
                        continue
                    except UnicodeDecodeError:
                        pass

        result.append(c)
        i += 1

    return "".join(result) if changed else text


@dataclass
class ClaudeCliResponse:
    """Parsed response from the claude CLI."""
    content: str
    is_error: bool = False
    session_id: str = ""
    # None = cost is genuinely UNKNOWN (unpriced model) — distinct from a real
    # $0.00. The ledger stores None honestly (UI shows "—"); every
    # aggregation/assignment site that needs a float MUST go through
    # cost_for_totals() below, never sum the raw field (GW3 P0 review fix A).
    total_cost_usd: Optional[float] = 0.0
    duration_ms: int = 0
    num_turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    # Prompt-cache token counts (GW3.2 Component 4). The SDK provider populates
    # these from usage; the CLI path leaves them at 0. Persisted by the ledger.
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    stop_reason: Optional[str] = None      # SDK provider only
    ledger_entry_id: Optional[str] = None  # set after the ledger records this call

    def cost_for_totals(self) -> float:
        """The cost as a summable float: honest-None (unpriced model) counts as
        $0 in totals, while the raw field stays None for honest display."""
        return self.total_cost_usd or 0.0


class ClaudeCliProvider:
    """LLM provider that calls the `claude` CLI as a subprocess.

    Usage:
        provider = ClaudeCliProvider(model="opus", effort="high")
        response = provider.chat("Write me a story concept")
        print(response.content)

        # Session continuity (first call creates, second resumes):
        r1 = provider.chat("Remember FLAMINGO", session_id="sess-1")
        r2 = provider.chat("What was the word?", session_id="sess-1", resume=True)
    """

    def __init__(
        self,
        model: str = "opus",
        effort: str = "high",
        command: str | None = None,
        timeout: int = 600,  # 10 min — Opus with --effort high needs 5-8 min on long context
    ):
        self.model = model
        self.effort = effort
        # Use claude.cmd directly with shell=False to avoid cmd.exe pipe
        # deadlocks on Windows when stdin is large (>4KB).
        if command is None:
            import shutil
            self.command = shutil.which("claude.cmd") or shutil.which("claude") or "claude"
        else:
            self.command = command
        self.timeout = timeout

    def chat(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        cache_prefix: Optional[str] = None,
        session_id: Optional[str] = None,
        resume: bool = False,
        allowed_tools: Optional[list[str]] = None,
        max_turns: Optional[int] = None,
        max_budget_usd: Optional[float] = None,
        max_retries: int = 0,
        retry_backoff: Optional[list[int]] = None,
        workflow: Optional[str] = None,
        project_id: Optional[str] = None,
        job_id: Optional[str] = None,
        on_delta: Optional[Callable[[str], None]] = None,
    ) -> ClaudeCliResponse:
        """Send a prompt to the claude CLI and return the parsed response.

        ``project_id``/``job_id`` are threaded into the ledger record for
        interface parity with the SDK provider (the factory may fall back to
        this provider, so the review pipeline passes them unconditionally).
        ``on_delta`` is accepted and IGNORED for the same parity reason — the
        CLI subprocess returns one JSON blob and cannot stream token deltas.
        ``cache_prefix`` (Component 1a parity) carries the per-project SUBSTRATE
        (rules/calibration/canon/anchors) now that call sites pass only the
        persona TAIL as ``system_prompt``. The CLI has no caching seam, so the
        prefix is FOLDED back into the system prompt (``prefix\\n\\ntail``) —
        behavior-preserving rollback, never a silent substrate drop.

        Args:
            prompt: The user prompt to send.
            system_prompt: Optional system prompt (passed via --system-prompt
                flag to override the default Claude Code system prompt).
            session_id: Optional session UUID for multi-turn conversations.
                On the first call, this creates the session (--session-id).
                On subsequent calls, set ``resume=True`` to rejoin it
                (--resume).
            resume: If True and session_id is set, use ``--resume`` instead
                of ``--session-id``.
            allowed_tools: Optional list of tool names the model may use.
                An empty list disables all tools (``--allowedTools ""``).
                None omits the flag entirely.
            max_turns: Optional max agentic turns.
            max_budget_usd: Optional spending cap for this call.
            max_retries: Number of retries on non-zero exit code (default 0).
                Timeouts and FileNotFoundError are never retried.
            retry_backoff: Sleep durations (seconds) between retries.
                Defaults to [5, 15] when max_retries > 0.

        Returns:
            ClaudeCliResponse with the result content and metadata.
        """
        if retry_backoff is None:
            retry_backoff = [5, 15]

        # GW3.2 review fix: fold the cached-substrate prefix back into the
        # system prompt (the SDK path sends it as a separate cached block; this
        # rollback path must send the SAME information). "\n\n" matches the
        # prompt builders' section separator.
        if cache_prefix:
            system_prompt = (f"{cache_prefix}\n\n{system_prompt}"
                             if system_prompt else cache_prefix)

        # Windows cmd.exe has an ~8K command-line limit (not the 32K raw
        # Win32 API limit).  When the system prompt is long, embed it in
        # stdin alongside the user prompt to avoid "command line too long".
        _MAX_CLI_ARG_CHARS = 6_000
        effective_system_prompt = system_prompt
        stdin_text = prompt
        if system_prompt and len(system_prompt) > _MAX_CLI_ARG_CHARS:
            logger.info(
                "System prompt too long for CLI arg (%d chars), embedding in stdin",
                len(system_prompt),
            )
            stdin_text = (
                f"<system-instructions>\n{system_prompt}\n"
                f"</system-instructions>\n\n{prompt}"
            )
            effective_system_prompt = None

        args = self._build_args(
            system_prompt=effective_system_prompt,
            session_id=session_id,
            resume=resume,
            allowed_tools=allowed_tools,
            max_turns=max_turns,
            max_budget_usd=max_budget_usd,
        )

        logger.info(
            "Calling claude CLI: model=%s effort=%s prompt_len=%d stdin_len=%d session=%s",
            self.model, self.effort, len(prompt), len(stdin_text), session_id or "none",
        )

        attempts = 1 + max_retries  # first attempt + retries
        last_response: Optional[ClaudeCliResponse] = None

        for attempt in range(attempts):
            t0 = time.time()
            cancellation.raise_if_canceled()  # nothing started, nothing to record
            try:
                result = self._run_cli(args, stdin_text)
            except JobCanceled:
                # The call was under way, so it may have cost something that the
                # killed CLI never reported: record it with the cost unknown.
                self._record_ledger(prompt, system_prompt, ClaudeCliResponse(
                    content="Canceled by the writer.", is_error=True,
                    total_cost_usd=None,
                    duration_ms=int((time.time() - t0) * 1000),
                ), workflow, project_id, job_id)
                raise
            except subprocess.TimeoutExpired:
                elapsed_ms = int((time.time() - t0) * 1000)
                logger.error(
                    "Claude CLI timed out after %dms (limit=%ds, stdin_len=%d, workflow=%s)",
                    elapsed_ms, self.timeout, len(stdin_text), workflow,
                )
                resp = ClaudeCliResponse(
                    content="Claude CLI timed out", is_error=True,
                    duration_ms=elapsed_ms,
                )
                self._record_ledger(prompt, system_prompt, resp, workflow, project_id, job_id)
                return resp
            except FileNotFoundError:
                # Never retry missing executable
                resp = ClaudeCliResponse(
                    content="claude CLI not found. Is it installed and on PATH?",
                    is_error=True,
                )
                self._record_ledger(prompt, system_prompt, resp, workflow, project_id, job_id)
                return resp

            if result.returncode != 0:
                stderr = result.stderr.strip()
                elapsed_ms = int((time.time() - t0) * 1000)
                logger.error(
                    "CLI exited with code %d after %dms (stderr_len=%d, stdout_len=%d, workflow=%s): %s",
                    result.returncode, elapsed_ms, len(stderr), len(result.stdout),
                    workflow, stderr[:500] or "(no stderr)",
                )
                last_response = ClaudeCliResponse(
                    content=stderr or f"claude CLI exited with code {result.returncode}",
                    is_error=True,
                    duration_ms=elapsed_ms,
                )
            else:
                last_response = self._parse_response(result.stdout)

            # Retry on any error (non-zero exit OR is_error in JSON body)
            if last_response.is_error and attempt < attempts - 1:
                backoff_idx = min(attempt, len(retry_backoff) - 1)
                sleep_secs = retry_backoff[backoff_idx]
                logger.warning(
                    "claude CLI failed (attempt %d/%d), retrying in %ds: %s",
                    attempt + 1, attempts, sleep_secs,
                    (last_response.content or "")[:200],
                )
                # Rebuild args with a fresh session ID to avoid
                # "Session ID is already in use" on retry.
                if session_id:
                    import uuid as _uuid
                    session_id = str(_uuid.uuid4())
                    args = self._build_args(
                        system_prompt=effective_system_prompt,
                        session_id=session_id,
                        resume=resume,
                        allowed_tools=allowed_tools,
                        max_turns=max_turns,
                        max_budget_usd=max_budget_usd,
                    )
                if sleep_secs > 0:
                    time.sleep(sleep_secs)
                continue

            self._record_ledger(prompt, system_prompt, last_response, workflow, project_id, job_id)
            return last_response

        # Should not reach here, but just in case
        final = last_response or ClaudeCliResponse(
            content="Unexpected retry loop exit", is_error=True,
        )
        self._record_ledger(prompt, system_prompt, final, workflow, project_id, job_id)
        return final

    def _run_cli(self, args: list[str], stdin_text: str) -> subprocess.CompletedProcess:
        """``subprocess.run``, except that inside a job a Cancel kills the CLI."""
        options: Dict[str, Any] = {
            "text": True,
            "cwd": None,
            "shell": False,  # shell=False avoids cmd.exe pipe deadlocks with large stdin
            "encoding": "utf-8",  # CLI outputs UTF-8; Windows defaults to CP1252
        }
        if not cancellation.in_job():
            return subprocess.run(args, input=stdin_text, capture_output=True,
                                  timeout=self.timeout, **options)

        process = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, **options)
        deadline = time.monotonic() + self.timeout
        pending: Optional[str] = stdin_text
        try:
            while True:
                try:
                    out, err = process.communicate(
                        input=pending, timeout=_CANCEL_POLL_SECONDS)
                    return subprocess.CompletedProcess(args, process.returncode, out, err)
                except subprocess.TimeoutExpired:
                    pending = None  # already handed over; Popen keeps sending it
                    cancellation.raise_if_canceled()
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(args, self.timeout)
        finally:
            if process.poll() is None:
                _kill_tree(process)

    def _record_ledger(
        self,
        prompt: str,
        system_prompt: Optional[str],
        response: ClaudeCliResponse,
        workflow: Optional[str],
        project_id: Optional[str] = None,
        job_id: Optional[str] = None,
    ) -> None:
        """Record this CLI call on the ledger (Phase 0) — the ONLY ledger write on
        the ``AI_PROVIDER=cli`` rollback path, invoked at all four success/error
        sites. Mirrors the SDK provider's ``_record_ledger``.

        Non-blocking: a ledger failure is logged but never propagates. (The legacy
        ``traces.jsonl`` file-trace was removed in GW3 Phase 5 / DM5 — Binding 9
        kept THIS ledger write intact; do not re-add a JSONL trace here.)
        """
        try:
            from app.services.ledger import record_ai_call
            entry_id = record_ai_call(
                workflow=workflow, provider="cli", model=self.model,
                prompt=prompt, system_prompt=system_prompt, response=response,
                project_id=project_id, job_id=job_id, effort=self.effort,
            )
            response.ledger_entry_id = entry_id
        except Exception:
            logger.debug("Ledger hook failed (non-fatal)", exc_info=True)

    def _build_args(
        self,
        system_prompt: Optional[str] = None,
        session_id: Optional[str] = None,
        resume: bool = False,
        allowed_tools: Optional[list[str]] = None,
        max_turns: Optional[int] = None,
        max_budget_usd: Optional[float] = None,
    ) -> list[str]:
        """Build the CLI argument list.

        Args:
            system_prompt: Override the default system prompt.
            session_id: Session UUID for multi-turn conversations.
            resume: When True and session_id is set, use ``--resume``
                instead of ``--session-id``.
            allowed_tools: Tool whitelist.  Empty list = no tools.
            max_turns: Max agentic turns.
            max_budget_usd: Spending cap in USD.
        """
        args = [
            self.command,
            "-p",
            "--output-format", "json",
            "--dangerously-skip-permissions",
            "--no-chrome",
            "--model", self.model,
        ]
        # self.effort may be None (a nullable route, Phase 5 Binding 7) — in
        # that case omit --effort entirely rather than passing a literal
        # None into the subprocess argv. Mirrors the SDK provider's guard
        # (anthropic_sdk_provider.py: `if self._supports_effort(...) and
        # self.effort`).
        if self.effort:
            args += ["--effort", self.effort]

        # Session handling: --session-id for first call, --resume for subsequent
        if session_id:
            if resume:
                args += ["--resume", session_id]
            else:
                args += ["--session-id", session_id]

        # --tools restricts which tools EXIST (model cannot see or use others).
        # --allowedTools only controls permission prompts, which is meaningless
        # with --dangerously-skip-permissions. Use --tools for actual restriction.
        if allowed_tools is not None:
            if allowed_tools:
                args += ["--tools", ",".join(allowed_tools)]
            else:
                args += ["--tools", ""]  # no tools at all

        if max_turns is not None:
            args += ["--max-turns", str(max_turns)]

        if max_budget_usd is not None:
            args += ["--max-budget-usd", str(max_budget_usd)]

        # Override the default Claude Code system prompt so the model
        # acts as a fiction writer, not a coding assistant.
        if system_prompt:
            args += ["--system-prompt", system_prompt]

        args.append("-")  # read from stdin
        return args

    def _parse_response(self, stdout: str) -> ClaudeCliResponse:
        """Parse the JSON output from the claude CLI."""
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError as e:
            logger.error("Failed to parse claude CLI JSON: %s", e)
            return ClaudeCliResponse(
                content=stdout.strip(),
                is_error=True,
            )

        if data.get("is_error"):
            error_msg = data.get("result") or data.get("error") or ""
            logger.error(
                "CLI returned is_error=true: msg=%s (session=%s, turns=%s, keys=%s, full=%s)",
                error_msg[:500] if error_msg else "no message",
                data.get("session_id", "?"),
                data.get("num_turns", "?"),
                list(data.keys()),
                json.dumps(data)[:1000],
            )
            return ClaudeCliResponse(
                content=error_msg if error_msg else json.dumps(data),
                is_error=True,
            )

        # Guard: CLI can return result=null (e.g., with extended thinking)
        result = data.get("result")
        if result is None:
            logger.warning(
                "CLI returned result=null (keys: %s, num_turns=%s, output_tokens=%s). "
                "Raw stdout length: %d",
                list(data.keys()), data.get("num_turns"),
                data.get("usage", {}).get("output_tokens"),
                len(stdout),
            )
            result = ""

        # Safety net: repair any residual CP-1252 mojibake in the result
        if isinstance(result, str):
            result = repair_mojibake(result)

        usage = data.get("usage", {})
        return ClaudeCliResponse(
            content=result,
            is_error=False,
            session_id=data.get("session_id", ""),
            # CLI contract: the CLI always prices its own calls, so an explicit
            # JSON null is normalized to 0.0 — None is reserved for the SDK
            # provider's honest-unknown (unpriced model) case (review fix A).
            total_cost_usd=data.get("total_cost_usd", 0.0) or 0.0,
            duration_ms=data.get("duration_ms", 0),
            num_turns=data.get("num_turns", 0),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )

    @staticmethod
    def extract_json(text: str) -> Dict[str, Any]:
        """Extract a JSON object from text that may contain surrounding prose.

        Tries in order:
        1. Parse the entire text as JSON
        2. Find a ```json fenced block
        3. Find the outermost { ... } match
        """
        text = text.strip()

        # 1. Direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # 2. Fenced code block
        fenced = re.search(r'```(?:json)?\s*\n([\s\S]*?)\n```', text)
        if fenced:
            try:
                return json.loads(fenced.group(1))
            except json.JSONDecodeError:
                pass

        # 3. Outermost braces
        match = re.search(r'\{[\s\S]*\}', text)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        raise ValueError(f"No valid JSON found in response ({len(text)} chars)")
