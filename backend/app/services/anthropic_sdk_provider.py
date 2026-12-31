"""Anthropic SDK provider — same contract as ClaudeCliProvider, no subprocess.

Phase 0 of the redesign roadmap (the archived project history (private-repo only)): replaces the Claude Code CLI
subprocess with the official ``anthropic`` Python SDK while returning the same
``ClaudeCliResponse`` dataclass, so orchestration code is unaffected.

Key differences from the CLI provider, by design (docs/fdd.md §5):

- **Sessions are app-owned.** The CLI's ``--session-id``/``--resume`` is
  replaced by an in-process conversation store keyed by session_id.  The
  durable record of any dialogue remains the artifacts the orchestrator
  persists to MongoDB (session transcripts etc.); this store only provides
  conversational continuity within a pipeline run.
- **Streaming.** All calls stream under the hood (prevents HTTP timeouts on
  long generations); pass ``on_delta`` to receive text chunks as they arrive.
- **Exact usage accounting.** input/output/cache tokens come from the API and
  cost is computed from the pricing table below, feeding the ledger.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional

from app.core.config import settings
from app.prompts.response_schemas import schema_for
from app.services import cancellation, model_pricing, model_routing_service
from app.services.cancellation import JobCanceled
from app.services.claude_cli_provider import ClaudeCliProvider, ClaudeCliResponse

logger = logging.getLogger(__name__)

# Stop reasons that mean "there is no usable reply" even though the API said 200.
# ``max_tokens`` is not here: truncated prose is still worth showing, and the
# JSON workflows reject truncated output in their own validators.
_UNUSABLE_STOPS = ("refusal", "schema_enforcement_failed")

# Models that think by default count that thinking against ``max_tokens``. The
# tiny per-workflow ceilings were sized for Haiku 4.5, which doesn't think.
_MIN_THINKING_MAX_TOKENS = 8192

_MAX_SESSIONS = 100  # FIFO cap on the in-process conversation store


class AnthropicSdkProvider:
    """LLM provider backed by the official Anthropic Python SDK.

    Mirrors ClaudeCliProvider.chat()'s signature and response type so the two
    are interchangeable behind app.services.provider_factory.get_provider().
    """

    # Class-level so every provider instance in a pipeline shares sessions,
    # matching the CLI's process-global session semantics.
    _sessions: "OrderedDict[str, List[dict]]" = OrderedDict()

    # One SDK client per timeout: each owns an HTTP connection pool, so building
    # a client per call paid for a new TLS handshake every time.
    _clients: Dict[tuple, Any] = {}
    _clients_lock = threading.Lock()

    def __init__(
        self,
        model: str = "opus",
        effort: str = "high",
        timeout: int = 600,
        command: str | None = None,  # accepted for interface parity; unused
        client=None,
    ):
        self.model = model
        self.effort = effort
        self.timeout = timeout
        self._client = client

    # -- session store -----------------------------------------------------

    @classmethod
    def reset_sessions(cls) -> None:
        cls._sessions.clear()

    @classmethod
    def _session_history(cls, session_id: str, resume: bool) -> List[dict]:
        if resume and session_id in cls._sessions:
            return cls._sessions[session_id]
        history: List[dict] = []
        cls._sessions[session_id] = history
        while len(cls._sessions) > _MAX_SESSIONS:
            cls._sessions.popitem(last=False)
        return history

    # -- client ------------------------------------------------------------

    def _get_client(self):
        if self._client is None:
            key = (settings.ANTHROPIC_API_KEY, float(self.timeout))
            with self._clients_lock:
                if key not in self._clients:
                    import anthropic
                    kwargs = {"timeout": float(self.timeout), "max_retries": 2}
                    if settings.ANTHROPIC_API_KEY:
                        kwargs["api_key"] = settings.ANTHROPIC_API_KEY
                    self._clients[key] = anthropic.Anthropic(**kwargs)
                self._client = self._clients[key]
        return self._client

    def _resolve_model(self) -> str:
        aliases = {
            "opus": settings.SDK_MODEL_OPUS,
            "sonnet": settings.SDK_MODEL_SONNET,
            "haiku": settings.SDK_MODEL_HAIKU,
            "fable": settings.SDK_MODEL_FABLE,
        }
        return aliases.get(self.model, self.model)

    # -- main entry point ----------------------------------------------------

    def chat(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        cache_prefix: Optional[str] = None,        # cached system prefix (Component 1a)
        session_id: Optional[str] = None,
        resume: bool = False,
        allowed_tools: Optional[list[str]] = None,  # interface parity; no tools in SDK path
        max_turns: Optional[int] = None,            # interface parity; single-turn calls
        max_budget_usd: Optional[float] = None,     # interface parity; enforced by ledger review
        max_retries: int = 0,
        retry_backoff: Optional[list[int]] = None,
        workflow: Optional[str] = None,
        on_delta: Optional[Callable[[str], None]] = None,
        project_id: Optional[str] = None,
        job_id: Optional[str] = None,
    ) -> ClaudeCliResponse:
        if retry_backoff is None:
            retry_backoff = [5, 15]

        model_id = self._resolve_model()
        history = self._session_history(session_id, resume) if session_id else []
        messages = history + [{"role": "user", "content": prompt}]

        kwargs: dict = {
            "model": model_id,
            "max_tokens": self._max_tokens(workflow, model_id),
            "messages": messages,
        }
        # Haiku 4.5 rejects `effort` and adaptive thinking; only send them to
        # model tiers that support them (Opus 4.5+/Sonnet 4.6+/Sonnet 5/Fable).
        # ``self.effort`` may now be None (a nullable route, Phase 5 Binding 7) —
        # in that case send no effort and let the API use its own default rather
        # than passing ``output_config={"effort": None}``.
        #
        # ``output_config`` also carries the per-workflow structured-output
        # schema (Component 2a), which must attach REGARDLESS of effort — even on
        # Haiku or an effort-absent route. So ``thinking`` stays effort-gated but
        # ``output_config`` is built unconditionally by ``_output_config`` and set
        # only when non-empty.
        if self._supports_effort(model_id) and self.effort:
            kwargs["thinking"] = {"type": "adaptive"}
        output_config = self._output_config(workflow, self.effort, model_id)
        if output_config:
            kwargs["output_config"] = output_config
        if system_prompt or cache_prefix:
            # A prefix-only call (empty tail) still sends its system content —
            # dropping a truthy cache_prefix because the tail is falsy would be
            # a silent substrate loss (GW3.2 review fix).
            kwargs["system"] = self._build_system(system_prompt, cache_prefix)

        # Ledger fidelity (GW3.2 Component 1b): the ledger's stored ``system_prompt``
        # must be the FULL system text, so wiring the substrate into ``cache_prefix``
        # never silently drops it from the record. "\n\n" matches the prompt
        # builders' section separator (table_prompts._join).
        if cache_prefix:
            ledger_system_prompt = (f"{cache_prefix}\n\n{system_prompt}"
                                    if system_prompt else cache_prefix)
        else:
            ledger_system_prompt = system_prompt

        logger.info(
            "Calling Anthropic SDK: model=%s effort=%s prompt_len=%d history=%d session=%s workflow=%s",
            model_id, self.effort, len(prompt), len(history), session_id or "none", workflow,
        )

        attempts = 1 + max_retries
        last_error: Optional[Exception] = None
        # Track the last attempt's stream + how much text we streamed, so a
        # streamed-then-errored call can be billed on the ledger (see below).
        last_stream = None
        last_streamed_chars = 0
        elapsed_ms = 0

        for attempt in range(attempts):
            t0 = time.time()
            last_stream = None
            last_streamed_chars = 0
            try:
                cancellation.raise_if_canceled()
                client = self._get_client()
                with client.messages.stream(**kwargs) as stream:
                    last_stream = stream
                    for event in stream:
                        # Every event, not just text: a canceled job must also
                        # stop while the model is still thinking.
                        cancellation.raise_if_canceled()
                        if event.type == "text":
                            last_streamed_chars += len(event.text)
                            if on_delta is not None:
                                on_delta(event.text)
                    message = stream.get_final_message()
                elapsed_ms = int((time.time() - t0) * 1000)
                response = self._to_response(message, session_id, elapsed_ms)
                if session_id and not response.is_error:
                    history.append({"role": "user", "content": prompt})
                    history.append({"role": "assistant", "content": response.content})
                self._record_ledger(workflow, model_id, prompt, ledger_system_prompt,
                                    response, project_id=project_id, job_id=job_id,
                                    effort=self.effort)
                return response
            except JobCanceled:
                # Whatever streamed before the cancel is billed; record it.
                self._record_failed_call(
                    "Canceled by the writer.", last_stream, last_streamed_chars,
                    int((time.time() - t0) * 1000), workflow, model_id, prompt,
                    ledger_system_prompt, session_id, project_id, job_id)
                raise
            except Exception as exc:  # SDK raises typed errors; all map to is_error
                last_error = exc
                elapsed_ms = int((time.time() - t0) * 1000)
                logger.error(
                    "Anthropic SDK call failed (attempt %d/%d, %dms, workflow=%s): %s",
                    attempt + 1, attempts, elapsed_ms, workflow, exc,
                )
                if attempt < attempts - 1:
                    sleep_secs = retry_backoff[min(attempt, len(retry_backoff) - 1)]
                    if sleep_secs > 0:
                        time.sleep(sleep_secs)
                    continue

        # All attempts failed. Output may already have streamed under the hood
        # (and been billed by Anthropic) before the error. Recording zeros here
        # would log billed spend as $0 — untracked money, and with max_retries=0
        # (single-turn generation) this is the only row for the call. Instead,
        # bill the error row with the best usage we can recover.
        return self._record_failed_call(
            f"Anthropic SDK error: {last_error}", last_stream, last_streamed_chars,
            elapsed_ms, workflow, model_id, prompt, ledger_system_prompt,
            session_id, project_id, job_id)

    def _record_failed_call(self, content, stream, streamed_chars, elapsed_ms,
                            workflow, model_id, prompt, system_prompt,
                            session_id, project_id, job_id) -> ClaudeCliResponse:
        """Ledger a call that ended without a usable reply, billing what it used."""
        # Estimate against the FULL system text (prefix + tail) — the substrate
        # was sent and billed even though it rode ``cache_prefix`` (GW3.2 fix).
        in_tok, out_tok, cache_read, cache_write = self._partial_usage(
            stream, streamed_chars, prompt, system_prompt)
        response = ClaudeCliResponse(
            content=content,
            is_error=True,
            session_id=session_id or "",
            total_cost_usd=self._compute_cost(
                model_id, in_tok, out_tok, cache_read, cache_write),
            duration_ms=elapsed_ms,
            num_turns=1,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
        )
        self._record_ledger(workflow, model_id, prompt, system_prompt,
                            response, project_id=project_id, job_id=job_id,
                            effort=self.effort)
        return response

    # -- helpers -------------------------------------------------------------

    # ~4 characters per token: the documented floor used to estimate streamed
    # output when the SDK exposes no partial usage. A rough non-zero number is
    # far better than logging already-billed output as $0.
    _CHARS_PER_TOKEN = 4

    @classmethod
    def _partial_usage(cls, stream, streamed_chars: int, prompt: str,
                       system_prompt: Optional[str]) -> tuple:
        """Best-effort token usage for a call that streamed then errored.

        Returns ``(input_tokens, output_tokens, cache_read, cache_write)``.

        Prefers the SDK's own partial usage: ``MessageStream`` keeps a
        ``current_message_snapshot`` whose ``usage`` is populated at
        ``message_start`` (input tokens) and updated on every ``message_delta``
        (cumulative output tokens) — i.e. exactly what Anthropic has billed so
        far. If that snapshot isn't available (e.g. the error hit before the
        first event, or a non-SDK stream object), fall back to estimating output
        from the streamed text at ~4 chars/token, with a matching best-effort
        input estimate from the prompt. Returns zeros only when nothing streamed
        and no snapshot exists (nothing was billed).
        """
        # 1) Exact partial usage from the SDK stream snapshot, if present.
        if stream is not None:
            try:
                snapshot = stream.current_message_snapshot
            except Exception:
                snapshot = None
            usage = getattr(snapshot, "usage", None)
            if usage is not None:
                in_tok = getattr(usage, "input_tokens", 0) or 0
                out_tok = getattr(usage, "output_tokens", 0) or 0
                cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
                cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
                if in_tok or out_tok or cache_read or cache_write:
                    return in_tok, out_tok, cache_read, cache_write

        # 2) Fallback: estimate from the text we streamed (and were billed for).
        out_est = streamed_chars // cls._CHARS_PER_TOKEN
        if streamed_chars:
            in_chars = len(prompt) + len(system_prompt or "")
            in_est = in_chars // cls._CHARS_PER_TOKEN
        else:
            # Nothing streamed and no snapshot: the call failed before producing
            # (billable) output, so zero is the honest record.
            in_est = 0
        return in_est, out_est, 0, 0

    @staticmethod
    def _build_system(system_prompt, cache_prefix=None):
        """Shape the ``system`` field for prompt caching (GW3.2 Component 1a).

        With a truthy ``cache_prefix``, return a two-block ``system`` list that
        marks the prefix block with ``cache_control`` (the substrate caches at
        ~0.1x on repeats). GA API shape — no beta header. With no cache_prefix,
        return ``system_prompt`` unchanged so behaviour is byte-identical to the
        bare-string path.
        """
        if cache_prefix:
            blocks = [{"type": "text", "text": cache_prefix,
                       "cache_control": {"type": "ephemeral"}}]
            if system_prompt:
                blocks.append({"type": "text", "text": system_prompt})
            return blocks
        return system_prompt

    @staticmethod
    def _supports_effort(model_id: str) -> bool:
        return model_id.startswith(
            ("claude-opus", "claude-sonnet", "claude-fable", "claude-haiku-5"))

    @classmethod
    def _max_tokens(cls, workflow: Optional[str], model_id: str) -> int:
        ceiling = model_routing_service.max_tokens_for(workflow)
        if cls._supports_effort(model_id):
            return max(ceiling, _MIN_THINKING_MAX_TOKENS)
        return ceiling

    def _output_config(self, workflow: Optional[str], effort: Optional[str],
                       model_id: str) -> dict:
        """Build the ``output_config`` for this call (GW3.2 Component 2a).

        Runs UNCONDITIONALLY (not gated on effort): merges the per-workflow JSON
        schema into ``format`` regardless of whether ``effort`` is present, so a
        schema attaches even on Haiku or a nullable-effort route. ``effort`` is
        only included when the model tier supports it and a value is set. Returns
        an empty dict when neither applies (the call site then omits the kwarg).

        ``model_id`` is the caller's already-resolved model — passed in (not
        re-resolved here) so this effort gate and chat()'s ``thinking`` gate can
        never evaluate against different models (GW3.2 review fix).
        """
        cfg: dict = {}
        if self._supports_effort(model_id) and effort:
            cfg["effort"] = effort
        schema = schema_for(workflow)
        if schema:
            cfg["format"] = {"type": "json_schema", "schema": schema}
        return cfg

    @staticmethod
    def _record_ledger(workflow, model_id, prompt, system_prompt, response,
                       project_id=None, job_id=None, effort=None) -> None:
        try:
            from app.services.ledger import record_ai_call
            entry_id = record_ai_call(
                workflow=workflow, provider="sdk", model=model_id,
                prompt=prompt, system_prompt=system_prompt, response=response,
                project_id=project_id, job_id=job_id, effort=effort,
            )
            response.ledger_entry_id = entry_id
        except Exception:
            logger.warning("Ledger hook failed (non-fatal)", exc_info=True)

    def _to_response(self, message, session_id: Optional[str], elapsed_ms: int) -> ClaudeCliResponse:
        content = "".join(
            block.text for block in message.content
            if getattr(block, "type", "") == "text"
        )
        stop_reason = getattr(message, "stop_reason", None)
        unusable = stop_reason in _UNUSABLE_STOPS
        if unusable:
            logger.warning("Model returned no usable reply: stop_reason=%s", stop_reason)
            content = f"Model stopped without a usable reply: {stop_reason}"
        elif stop_reason == "max_tokens":
            logger.warning("Model reply was cut off at max_tokens")

        usage = getattr(message, "usage", None)
        input_tokens = getattr(usage, "input_tokens", 0) or 0
        output_tokens = getattr(usage, "output_tokens", 0) or 0
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0

        return ClaudeCliResponse(
            content=content,
            is_error=unusable,
            stop_reason=stop_reason,
            session_id=session_id or "",
            total_cost_usd=self._compute_cost(
                getattr(message, "model", self._resolve_model()),
                input_tokens, output_tokens, cache_read, cache_write,
            ),
            duration_ms=elapsed_ms,
            num_turns=1,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
        )

    @staticmethod
    def _compute_cost(model_id: str, input_tokens: int, output_tokens: int,
                      cache_read: int = 0, cache_write: int = 0) -> Optional[float]:
        cost = model_pricing.cost_usd(
            model_id, input_tokens, output_tokens, cache_read, cache_write)
        if cost is None:
            # Honest UNKNOWN, not a silent $0: the ledger stores null and the UI
            # shows "—". (A priced model with zero usage still returns 0.0.)
            logger.warning(
                "No price for model %s; cost recorded as UNKNOWN (null), not $0 "
                "— add it to model_pricing.RATES", model_id)
        return cost

    # JSON extraction is provider-independent; reuse the CLI implementation.
    extract_json = staticmethod(ClaudeCliProvider.extract_json)
