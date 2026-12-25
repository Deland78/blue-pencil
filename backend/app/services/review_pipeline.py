"""Review pipeline (Phase 2, docs/fdd.md §2.3) — the AI work behind a review.

Two job targets, both handed a :class:`JobContext`:

- :func:`run_review` — an editorial pass over the current manuscript version:
  an Opus *letter* (always) and, at full depth, a Sonnet *comments* line pass.
  The letter streams to the client as batched deltas. Both passes get ONE
  bounded parse retry. If the letter fails the whole review fails; if only the
  comments fail *after* the letter is persisted, the letter is delivered and a
  warning is emitted — a good letter is never lost to a flaky second pass.
- :func:`run_fix_generation` — generate a single anchored fix. The span is
  re-resolved against the *live* block first; if the writer has moved that text
  the job fails honestly and the issue is left untouched.

Every provider call passes ``project_id`` + ``job_id`` so the ledger can tie
spend to the review. No billed calls in tests — the provider factory is
monkeypatched with a scripted fake.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable, List, Optional, Tuple

from app.core.database import db
from app.models.review import IssueAnchor, ReviewIssue, ScoreEntry
from app.prompts.review_prompts import (
    build_comments_prompt,
    build_fix_prompt,
    build_letter_prompt,
    render_manuscript,
)
from app.prompts.table_prompts import CONCEPT_MODE_PREAMBLE
from app.services import (
    concept_service,
    document_service,
    ledger,
    model_routing_service,
    persona_context,
    review_service,
)
from app.services.cancellation import JobCanceled
from app.services.job_progress import emit_progress
from app.services.anchor_service import resolve_anchor
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.provider_factory import get_provider
from app.services.stream_emitter import BatchedDeltaEmitter
from app.services.user_errors import to_user_message

logger = logging.getLogger(__name__)


# --- helpers -----------------------------------------------------------------


class _LetterStreamDecoder:
    """Incremental extractor for the ``letter_md`` string value of the letter
    JSON envelope.

    The model streams raw JSON — ``{"letter_md": "Dear...", "scorecard": ...}``
    — but the client must see only decoded letter prose, never braces, keys, or
    escape sequences. This is a tiny streaming state machine:

    - ``seek``: buffer raw text until ``"letter_md"\\s*:\\s*"`` completes (the
      pattern itself may be split across chunks — the buffer is kept whole);
    - ``string``: decode the JSON string char by char, carrying escape state
      (``\\`` at a chunk boundary, or a partially received ``\\uXXXX``) across
      ``feed`` calls;
    - ``done``: the value's closing quote was seen; everything after (the
      scorecard) is dropped.

    The parse contract is untouched — the FULL buffered response is still
    strict-JSON-parsed at the end of the pass; this only cleans the live feed.
    Known limit: astral-plane characters arrive as surrogate pairs and would
    stream as two lone surrogates (the persisted letter is unaffected).
    """

    _ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f",
                '"': '"', "\\": "\\", "/": "/"}
    _KEY_RE = re.compile(r'"letter_md"\s*:\s*"')

    def __init__(self):
        self._state = "seek"          # seek | string | done
        self._pre = ""                # raw buffer while seeking the key
        self._esc: Optional[str] = None  # pending escape body (after the backslash)
        self._high: Optional[int] = None  # pending high surrogate awaiting its low half

    def feed(self, chunk: str) -> str:
        """Consume a raw chunk, return whatever decoded letter text it yields."""
        if self._state == "done" or not chunk:
            return ""
        if self._state == "seek":
            self._pre += chunk
            m = self._KEY_RE.search(self._pre)
            if not m:
                return ""
            rest = self._pre[m.end():]
            self._pre = ""
            self._state = "string"
            return self._decode(rest)
        return self._decode(chunk)

    def _decode(self, s: str) -> str:
        out: List[str] = []
        i, n = 0, len(s)
        while i < n and self._state == "string":
            if self._esc is not None:
                self._esc += s[i]
                i += 1
                decoded = self._finish_escape_if_complete()
                if decoded is not None:
                    out.append(decoded)
                continue
            ch = s[i]
            if ch == "\\":
                self._esc = ""
                i += 1
            elif ch == '"':
                self._state = "done"   # end of letter_md; drop the rest
            else:
                out.append(ch)
                i += 1
        return "".join(out)

    def _finish_escape_if_complete(self) -> Optional[str]:
        """Resolve ``self._esc`` if it now forms a full escape, else None.

        Astral-plane characters arrive as a surrogate pair (``\\uD83D\\uDE00``).
        A lone surrogate is not BSON-encodable, so a decoded high surrogate is
        held pending and combined with its following low surrogate; unpaired
        surrogates are dropped rather than leaked into the stream.
        """
        esc = self._esc
        if esc and esc[0] == "u":
            if len(esc) < 5:           # \uXXXX still incomplete
                return None
            self._esc = None
            try:
                code = int(esc[1:5], 16)
            except ValueError:
                self._high = None      # abandon any pending high half
                return ""              # malformed hex: drop rather than crash
            if 0xD800 <= code <= 0xDBFF:
                self._high = code      # high surrogate: hold for its low half
                return None
            if 0xDC00 <= code <= 0xDFFF:
                if self._high is not None:
                    combined = 0x10000 + ((self._high - 0xD800) << 10) + (code - 0xDC00)
                    self._high = None
                    return chr(combined)
                return ""              # lone low surrogate: drop
            self._high = None          # any pending high was unpaired: drop it
            return chr(code)
        self._high = None              # a non-\u escape breaks a pending pair
        self._esc = None
        return self._ESCAPES.get(esc, esc)


def _extract_json(text: str) -> dict:
    """Strict-ish JSON parse: whole-string first, then fenced/outermost braces.

    Reuses the provider's extractor (raises ``ValueError`` when nothing parses),
    so a chatty model that wraps its JSON in prose still parses, but genuine
    garbage triggers the bounded retry.
    """
    return ClaudeCliProvider.extract_json(text)


def _retry_prompt(original: str, error: str) -> str:
    return (
        f"{original}\n\n---\n"
        f"Your previous reply could not be used: {error}\n"
        "Reply again with ONLY a single valid JSON object matching the contract "
        "exactly — no prose, no markdown fences."
    )


def _run_pass(
    provider,
    system: str,
    messages: List[dict],
    *,
    workflow: str,
    project_id: str,
    job_id: str,
    on_delta: Optional[Callable[[str], None]] = None,
    flush: Optional[Callable[[], None]] = None,
    validate: Optional[Callable[[dict], Any]] = None,
    max_attempts: int = 2,
    cache_prefix: Optional[str] = None,
) -> Tuple[Any, Optional[str]]:
    """Run one provider pass with ONE bounded retry on parse/provider failure.

    Returns ``(validated_result, ledger_entry_id)``. Raises the last error when
    every attempt fails. Streaming (``on_delta``) runs on the first attempt only
    so a retry does not double-stream the letter.

    ``cache_prefix`` (GW3.2 Component 1b) is the per-project substrate forwarded to
    the provider for prompt caching; ``None`` (the review passes) is byte-identical
    to before — the SDK provider only shapes a cached system block when it's set.
    """
    base = messages[-1]["content"]
    prompt = base
    last_err: Optional[Exception] = None

    for attempt in range(max_attempts):
        resp = provider.chat(
            prompt=prompt,
            system_prompt=system,
            on_delta=on_delta if attempt == 0 else None,
            workflow=workflow,
            project_id=project_id,
            job_id=job_id,
            allowed_tools=[],
            max_turns=1,
            cache_prefix=cache_prefix,
        )
        if flush:
            flush()
        if getattr(resp, "is_error", False):
            last_err = RuntimeError(resp.content or "provider error")
            prompt = _retry_prompt(base, f"provider error: {resp.content}")
            continue
        try:
            data = _extract_json(resp.content)
            result = validate(data) if validate else data
            return result, getattr(resp, "ledger_entry_id", None)
        except Exception as exc:  # parse or model-validation failure
            last_err = exc
            prompt = _retry_prompt(base, str(exc))
            continue

    raise last_err or RuntimeError(f"{workflow} pass produced no usable output")


def _load_calibration(project_id: str) -> Tuple[List[dict], List[dict]]:
    """Best-effort read of house rules + calibration passages for context.

    Resolves the project's genres from Mongo, then delegates to the shared
    :func:`persona_context.load_calibration` (the ONE best-effort loader the
    review pipeline and the table share). Calibration is optional flavor; a
    lookup failure (e.g. a non-ObjectId project id in a unit test) degrades to
    ``([], [])`` there without failing the review.
    """
    genres: List[str] = []
    try:
        from bson import ObjectId

        project = db.db.projects.find_one({"_id": ObjectId(project_id)})
        if project:
            genres = project.get("genre", []) or []
    except Exception:
        genres = []
    return persona_context.load_calibration(genres, project_id)


def _load_voice_anchors(project_id: str) -> List[dict]:
    """Best-effort read of the project's APPROVED voice anchors (Phase 5, §2.3).

    Delegates to the shared :func:`persona_context.load_voice_anchors`. Only
    approved anchors are returned — ``approved_anchors`` is the single shared
    injection filter both review and expand call, so the exemplar block is
    identical on every surface. With no approved anchors this returns ``[]`` and
    every downstream step is Phase-2-identical (no exemplar block, no drift
    instruction, empty context)."""
    return persona_context.load_voice_anchors(project_id)


def _basis_version(project_id: str) -> Tuple[int, List[dict]]:
    """The immutable version the review reads: latest snapshot's blocks.

    Assumes the caller already ran ``_snapshot_if_differs`` so unsaved edits are
    captured. Falls back to live manuscript blocks (version 0) if no snapshot
    exists yet.

    **Promotion (GW3 P0 review fix G):** the selected basis may be a
    ``kind="auto"`` row (the before-review snapshot is a no-op when a fresh
    cadence checkpoint already captured the state). Auto rows are PRUNABLE —
    losing the basis would 404 ``versions/{n}`` for this review and silently
    degrade anchor ordering to the live manuscript. The review pins it, so
    promote it to ``kind="manual"`` (name intact) the moment it's selected.
    """
    versions = document_service.list_versions(project_id)
    if versions:
        number = versions[0]["number"]
        version = document_service.get_version(project_id, number)
        if version is not None and version.get("kind") == "auto":
            db.db[document_service.VERSIONS].update_one(
                {"_id": version["_id"], "kind": "auto"},
                {"$set": {"kind": "manual"}},
            )
        return number, (version or {}).get("blocks", [])
    manuscript = document_service.get_or_create_manuscript(project_id)
    return manuscript.get("version_count", 0), manuscript.get("blocks", [])


# --- review ------------------------------------------------------------------


def run_review(ctx, project_id: str, review_id: str, depth: str,
               basis: str = "manuscript") -> dict:
    """Job target: run an editorial review over the current manuscript version.

    A top-level guard guarantees a TERMINAL review status: any exception
    anywhere in the pipeline (snapshotting, prompting, persisting — not just
    the provider call) marks the review ``failed`` before re-raising, so a
    failed job can never strand its review in ``running``.

    ``basis`` is ``"manuscript"`` (default, unchanged) or ``"concept"`` (GW3.2
    c1: a LETTER-ONLY read of the concept doc — no comments pass, no
    manuscript-version snapshot/promotion/pin, concept-altitude framing).
    """
    # Reap check (review fix F): if the review was reaped (failed) in the
    # create->submit window, its queued job still starts — exit BEFORE any
    # provider call so a reaped review never spends money or resurrects.
    review = review_service.get_review_doc(review_id)
    if review is not None and review.get("status") == "failed":
        logger.warning(
            "Review %s was reaped before its job started — skipping (no spend)",
            review_id,
        )
        return {"review_id": review_id, "status": "failed",
                "skipped": "reaped before start"}
    try:
        return _run_review_inner(ctx, project_id, review_id, depth, basis)
    except JobCanceled:
        # Conditional: a cancel during the comments pass has already delivered
        # the letter as "done", and that must stand.
        review_service.set_status(
            review_id, "failed", expected_status="running",
            error="You canceled this read before it finished.")
        raise
    except Exception as exc:
        logger.error("Review %s failed: %s", review_id, exc, exc_info=True)
        try:
            # The review row's ``error`` is served whole by GET /reviews/{id} and
            # shown in the UI, so it must never carry a raw provider/SDK string or
            # a transcript — the raw exception is logged above; the writer sees a
            # sanitized human sentence (P1 kill-list).
            review_service.set_status(
                review_id, "failed", error=to_user_message(exc)[:500]
            )
        except Exception:
            logger.warning("Could not mark review %s failed", review_id, exc_info=True)
        raise


def _run_review_inner(ctx, project_id: str, review_id: str, depth: str,
                      basis: str = "manuscript") -> dict:
    if basis == "concept":
        depth = "letter"                       # a concept read is LETTER-ONLY
        version_number = None                  # no manuscript version pinned
        concept = concept_service.get_or_create_concept(project_id)
        basis_blocks = concept.get("blocks", [])
        # NO _snapshot_if_differs, NO _basis_version (no auto→manual promotion),
        # NO set_version.
    else:
        document_service._snapshot_if_differs(project_id, "before review")
        version_number, basis_blocks = _basis_version(project_id)
        review_service.set_version(review_id, version_number)

    manuscript_text = render_manuscript(basis_blocks)
    rules, examples = _load_calibration(project_id)
    anchors = _load_voice_anchors(project_id)

    # Context disclosure (DM1): persist what this review job was GIVEN at review
    # START, so the "what the AI knew" affordance reads a stored fact, not a
    # reconstruction. Empty anchors → an empty voice_anchor_ids list (honest).
    _persist_context(review_id, anchors, rules)

    # --- letter pass (Opus, streamed) — failure fails the whole review ---
    system, messages = build_letter_prompt(
        manuscript_text, rules, examples, "house-editor", anchors=anchors
    )
    # Concept-basis reads reframe the letter to concept altitude (premise/cast/
    # central-problem/world), not line-level prose critique. Manuscript reads are
    # byte-identical to before (no preamble). The comments pass is already skipped
    # because ``depth`` was forced to "letter" above.
    if basis == "concept":
        system = f"{CONCEPT_MODE_PREAMBLE}\n\n{system}"
    batcher = BatchedDeltaEmitter(ctx, decoder=_LetterStreamDecoder())
    wants_comments = depth == "letter+comments"
    if wants_comments:
        emit_progress(ctx, 1, 2, "writing the letter")
    letter_model, letter_effort = model_routing_service.get_route("review.letter")
    result, letter_entry_id = _run_pass(
        get_provider(model=letter_model, effort=letter_effort),
        system, messages,
        workflow="review.letter",
        project_id=project_id, job_id=ctx.job_id,
        on_delta=batcher, flush=batcher.flush,
        validate=_validate_letter,
    )

    review_service.persist_letter(
        review_id, result["letter_md"], result["scorecard"], letter_entry_id
    )
    # DM2: the letter is DELIVERED, never "decided" — auto-resolve its ledger row
    # to ``accepted`` at delivery. A later dismiss at the table overrides it
    # (Binding 3). Best-effort — never breaks the review.
    ledger.resolve_informational(letter_entry_id, "accepted")

    # --- comments pass (Sonnet) — only at full depth; failure keeps letter ---
    delivered_depth = "letter"
    if wants_comments:
        emit_progress(ctx, 2, 2, "marking the page")
        try:
            c_system, c_messages = build_comments_prompt(
                manuscript_text, rules, examples, anchors=anchors
            )
            comments_model, comments_effort = model_routing_service.get_route("review.comments")
            issues_raw, comments_entry_id = _run_pass(
                get_provider(model=comments_model, effort=comments_effort),
                c_system, c_messages,
                workflow="review.comments",
                project_id=project_id, job_id=ctx.job_id,
                validate=_validate_comments,
            )
            issues = _build_issues(review_id, project_id, issues_raw, basis_blocks, anchors)
            review_service.persist_issues(review_id, issues, comments_entry_id)
            delivered_depth = "letter+comments"
        except JobCanceled:
            # The letter is written and paid for: deliver it, then stop.
            review_service.set_status(
                review_id, "done", expected_status="running", depth="letter")
            ctx.emit("artifact", {"review_id": review_id})
            raise
        except Exception as exc:
            # The letter is already persisted — deliver it and flag the miss.
            logger.warning("Review %s comments pass failed: %s", review_id, exc)
            ctx.emit("warning", {
                "message": "The letter is ready, but the line-comment pass failed.",
                "delivered": "letter",
                "detail": to_user_message(exc),
            })

    # Conditional completion (review fix F): only a still-running review can
    # become "done" — if it was reaped mid-run, leave it failed (the spend is
    # sunk, but a reaped review must never resurrect).
    completed = review_service.set_status(
        review_id, "done", expected_status="running", depth=delivered_depth
    )
    if not completed:
        logger.warning(
            "Review %s was reaped mid-run — leaving its terminal status as-is",
            review_id,
        )
        return {"review_id": review_id, "status": "failed",
                "skipped": "reaped mid-run"}
    ctx.emit("artifact", {"review_id": review_id})
    return {"review_id": review_id, "status": "done", "depth": delivered_depth}


def _persist_context(review_id: str, anchors: List[dict], rules: List[dict]) -> None:
    """Write the review's context disclosure (§1.2/§2.3): the ids of what the
    job was handed — the "what the AI knew" affordance. Best-effort — a
    disclosure-write failure must never fail the review (the letter/comments are
    the product)."""
    context = {
        "voice_anchor_ids": [a["id"] for a in anchors if a.get("id")],
        "rule_ids": [str(rid) for r in rules
                     if (rid := (r.get("id") or r.get("_id")))],
    }
    try:
        db.db[review_service.REVIEWS].update_one(
            {"_id": review_id}, {"$set": {"context": context}}
        )
    except Exception:
        logger.warning("Could not persist review %s context disclosure",
                       review_id, exc_info=True)


def _validate_letter(data: dict) -> dict:
    """Coerce the letter payload into typed models (raises ``ValueError`` on a
    bad shape, which triggers the bounded retry). ``ScoreEntry`` enforces
    score 1-10; duplicate dimensions are deduped keep-first."""
    if "letter_md" not in data:
        raise ValueError("missing key letter_md")
    letter_md = data["letter_md"]
    if not isinstance(letter_md, str):
        raise ValueError("letter_md must be a string")
    if not letter_md.strip():
        raise ValueError("letter_md is empty — a blank letter is a failed pass")
    scorecard: List[ScoreEntry] = []
    seen: set = set()
    for entry in data.get("scorecard", []):
        parsed = ScoreEntry(**entry)
        if parsed.dimension in seen:
            continue  # duplicate dimension: keep the first occurrence
        seen.add(parsed.dimension)
        scorecard.append(parsed)
    return {"letter_md": letter_md, "scorecard": scorecard}


def _validate_comments(data: dict) -> List[dict]:
    """The comments contract REQUIRES an ``issues`` list. A missing key or a
    non-list is a contract violation that must burn the retry — silently
    treating it as zero issues would be indistinguishable from a clean
    manuscript (and billed). An empty list stays legitimate."""
    if "issues" not in data:
        raise ValueError("missing key issues")
    issues = data["issues"]
    if not isinstance(issues, list):
        raise ValueError("issues must be a list")
    return issues


def _drift_contrast(
    raw: dict, dimension: str, anchor_by_id: dict
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve ``(contrast, contrast_anchor_id)`` for a ``voice_drift`` issue,
    validating the model-cited anchor id server-side (ask_canon's citation idiom).

    Only ``voice_drift`` issues carry a contrast pairing. A cited id that is not
    an APPROVED anchor from THIS review is a hallucination — both fields drop to
    ``None`` (the note still lands as an ordinary comment, never fabricating a
    "this sounds like you" side with no real anchor behind it). When the id is
    valid, ``contrast`` is taken from the model, falling back to the anchor's own
    stored text so the pairing is never empty."""
    if dimension != "voice_drift":
        return None, None
    cid = raw.get("contrast_anchor_id")
    anchor = anchor_by_id.get(cid) if cid is not None else None
    if anchor is None:
        return None, None
    contrast = raw.get("contrast")
    if not (isinstance(contrast, str) and contrast.strip()):
        contrast = anchor.get("text")
    return contrast, cid


def _build_issues(
    review_id: str, project_id: str, issues_raw: List[dict],
    basis_blocks: List[dict], anchors: Optional[List[dict]] = None,
) -> List[ReviewIssue]:
    """Anchor each raw issue's verbatim quote to the reviewed blocks. Quotes
    that don't match anchor to ``None`` (bucketed as general notes downstream —
    the note is never dropped). Severity is normalized (strip + lowercase)
    before enum validation; an issue is skipped only if it is STILL invalid
    after normalization, or if it carries no information at all (both summary
    and quote empty). A single bad issue is never fatal to the pass.

    ``voice_drift`` issues additionally carry a ``contrast``/``contrast_anchor_id``
    pairing, mapped + validated by :func:`_drift_contrast` (hallucinated anchor
    ids dropped)."""
    anchor_by_id = {a["id"]: a for a in (anchors or []) if a.get("id")}
    issues: List[ReviewIssue] = []
    for raw in issues_raw:
        try:
            quote = raw.get("quote", "") or ""
            summary = (raw.get("summary") or "").strip()
            if not summary and not quote.strip():
                logger.warning("Skipping empty review issue (no summary, no quote): %r", raw)
                continue
            # A MISSING severity key defaults to "should" (a reasonable middle
            # rung); a present-but-wrong value ("banana", "") still fails enum
            # validation below and skips the issue.
            if "severity" not in raw:
                severity = "should"
            else:
                severity = (raw.get("severity") or "").strip().lower()
            dimension = raw.get("dimension", "")
            contrast, contrast_anchor_id = _drift_contrast(raw, dimension, anchor_by_id)
            anchor = resolve_anchor(quote, basis_blocks)
            issues.append(ReviewIssue(
                review_id=review_id,
                project_id=project_id,
                severity=severity,
                dimension=dimension,
                summary=summary,
                quote=quote,
                anchor=anchor,
                proposed_fix=raw.get("proposed_fix"),
                rule_ids=raw.get("rule_ids", []) or [],
                contrast=contrast,
                contrast_anchor_id=contrast_anchor_id,
            ))
        except Exception:
            logger.warning("Skipping malformed review issue: %r", raw, exc_info=True)
    return issues


# --- fix generation ----------------------------------------------------------


def _reresolve_span(issue: dict, live_blocks: List[dict]) -> Optional[IssueAnchor]:
    """Re-anchor an issue against the CURRENT manuscript blocks.

    Cascade: (1) stored offsets still hold verbatim → (2) matched_text found
    elsewhere in the same block → (3) the verbatim quote resolves anywhere in
    the live blocks. Returns a non-insertion anchor (matched_text non-empty) or
    ``None`` when the text this comment referred to has genuinely changed.
    """
    by_id = {b["id"]: b for b in live_blocks}
    anchor = issue.get("anchor")
    if anchor:
        block = by_id.get(anchor.get("block_id"))
        matched = anchor.get("matched_text") or ""
        if block is not None and matched:
            text = block.get("text") or ""
            start, end = anchor.get("start", 0), anchor.get("end", 0)
            if 0 <= start <= end <= len(text) and text[start:end] == matched:
                return IssueAnchor(block_id=block["id"], start=start, end=end, matched_text=matched)
            idx = text.find(matched)
            if idx != -1:
                return IssueAnchor(
                    block_id=block["id"], start=idx, end=idx + len(matched), matched_text=matched
                )
    return resolve_anchor(issue.get("quote"), live_blocks)


def run_fix_generation(
    ctx, project_id: str, review_id: str, issue_id: str, auto_apply: bool = False
) -> dict:
    """Job target: generate a single anchored fix for one issue.

    When ``auto_apply`` is set (the request already checked the block was AI-owned
    at submit time) the drafted fix is applied on completion via
    ``apply_span(actor="ai", accepted=False)``. The service-level write rule
    re-enforces at completion, so if the writer *claimed* the block between the
    request and now the apply is rejected — that rejection is recorded on the
    issue as an honest note and the job still succeeds (the pending fix stays so
    the writer can accept it by hand)."""
    issue = review_service.get_issue(issue_id)
    if issue is None:
        raise ValueError(f"unknown issue {issue_id}")

    manuscript = document_service.get_or_create_manuscript(project_id)
    live_blocks = manuscript.get("blocks", [])
    refreshed = _reresolve_span(issue, live_blocks)
    if refreshed is None:
        # Honest failure: the writer has moved on from the text this note marked.
        raise RuntimeError("the text this comment referred to has changed")

    block = next(b for b in live_blocks if b["id"] == refreshed.block_id)
    system, messages = build_fix_prompt(
        block_text=block.get("text") or "",
        span_start=refreshed.start,
        span_end=refreshed.end,
        issue_summary=issue.get("summary", ""),
        proposed_fix=issue.get("proposed_fix"),
    )
    fix_model, fix_effort = model_routing_service.get_route("review.fix")
    new_text, entry_id = _run_pass(
        get_provider(model=fix_model, effort=fix_effort),
        system, messages,
        workflow="review.fix",
        project_id=project_id, job_id=ctx.job_id,
        validate=lambda d: _validate_fix(d, refreshed.matched_text),
    )

    pending_fix = {
        "block_id": refreshed.block_id,
        "start": refreshed.start,
        "end": refreshed.end,
        "matched_text": refreshed.matched_text,  # refreshed anchor, guaranteed non-empty
        "new_text": new_text,
        "job_id": ctx.job_id,
        "ledger_entry_id": entry_id,
    }
    stored = review_service.set_pending_fix(issue_id, pending_fix)
    if not stored:
        # The writer closed the note (dismissed/applied) while the model was
        # drafting: the store was refused, so the draft is discarded — acting
        # on the LOCAL pending dict here (above all auto-applying it) would
        # rewrite the manuscript for a closed note.
        message = ("This note was closed while the fix was drafting; "
                   "the draft was discarded.")
        logger.info("Fix draft discarded for closed issue %s", issue_id)
        ctx.emit("warning", {"message": message, "issue_id": issue_id})
        return {"issue_id": issue_id, "discarded": True}

    if auto_apply:
        _auto_apply_fix(ctx, project_id, issue_id, pending_fix)

    ctx.emit("artifact", {"issue_id": issue_id})
    return {"issue_id": issue_id, "pending_fix": pending_fix}


def _auto_apply_fix(ctx, project_id: str, issue_id: str, pending_fix: dict) -> None:
    """Apply a freshly-drafted fix on the job thread (auto-apply path).

    A ``WriteRuleViolation``/``StaleFixError`` here means the writer changed or
    claimed the block after the request was validated — an honest, expected
    race. We record it on the issue as a note and leave the pending fix in place
    (the writer can still accept it manually); the job never crashes on it.
    """
    try:
        document_service.apply_span(
            project_id,
            block_id=pending_fix["block_id"],
            start=pending_fix["start"],
            end=pending_fix["end"],
            matched_text=pending_fix["matched_text"],
            new_text=pending_fix["new_text"],
            job_id=pending_fix.get("job_id"),
            actor="ai",
            accepted=False,
        )
        # applied issues must not carry a live-looking fix
        review_service.set_issue_state(issue_id, "applied", pending_fix=None)
        from app.services import ledger
        ledger.set_outcome(
            pending_fix.get("ledger_entry_id"),
            {"issue_id": issue_id, "action": "accepted"},
        )
    except (document_service.WriteRuleViolation, document_service.StaleFixError,
            KeyError) as exc:
        # KeyError = the block was deleted during generation — same honest
        # outcome as a mid-flight claim: note it, keep the fix, don't crash.
        logger.info("Auto-apply blocked for issue %s: %s", issue_id, exc)
        note = ("This fix could not be auto-applied because the text changed "
                "after it was requested. Review it and apply it yourself if "
                "you still want it.")
        review_service.append_thread_message(issue_id, {
            "role": "editor",
            "text": note,
            "kind": "auto_apply_blocked",
        })
        ctx.emit("warning", {
            "message": note,        # same shape as the review-pass warning
            "issue_id": issue_id,
            "detail": to_user_message(exc),
        })


def _validate_fix(data: dict, matched_text: str) -> str:
    """Enforce the fix prompt's own contract before apply_span ever meets the
    output (each violation raises ValueError → the bounded retry). Empty
    new_text is legal (a deletion); a newline or a no-op replacement is not."""
    if "new_text" not in data:
        raise ValueError("fix output missing new_text")
    new_text = data["new_text"]
    if not isinstance(new_text, str):
        raise ValueError("new_text must be a string")
    if "\n" in new_text or "\r" in new_text:
        raise ValueError("new_text must not contain newline characters")
    if new_text == matched_text:
        raise ValueError("new_text is identical to the selected span (no-op fix)")
    return new_text
