"""Writer proposal generation legs — GW3 Phase 3 "The Slips", Task 2.

A proposal is a Writer artifact that arrives in the thread as a paper slip the
writer can Accept / Revise / Decline. Three request modes ride the Phase-2
``table.turn`` pipeline (dispatched from :func:`table_pipeline.run_table_turn`
when the author turn's ``payload.request`` is set):

- ``proposal`` — a span diff: resolve the brought-to-the-table quote against the
  LIVE manuscript blocks (``resolve_anchor``), then generate a surgical
  replacement for that span. If the anchor can't be resolved (the text moved or
  is ambiguous) we NEVER waste a provider call — an honest ``system`` turn says
  the text has moved.
- ``append`` — continue-from-here: generate 1–N continuation paragraphs from the
  manuscript tail.
- ``revise`` — regenerate a prior proposal with the writer's feedback, atomically
  marking the old slip ``superseded`` and posting a fresh ``pending`` slip.

Generation reuses the proven ``review_pipeline`` machinery: ``_run_pass`` (one
bounded retry on a malformed JSON envelope or provider error, ``allowed_tools=[]``
/``max_turns=1`` locked on every call) and ``_reresolve_span``/``resolve_anchor``
for anchoring. A provider failure that survives the retry persists a durable
``system``-error turn (so the desk shows what happened and a retry can re-run the
leg) and raises — the job fails honestly, never dead air.

No billed calls in tests: ``get_provider`` is patched on this module, mirroring
``table_pipeline``.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from app.prompts.table_prompts import (
    append_system_prompt_split,
    build_append_user_prompt,
    build_proposal_user_prompt,
    proposal_system_prompt_split,
)
from app.services import document_service, model_routing_service, table_service
from app.services.anchor_service import resolve_anchor
from app.services.provider_factory import get_provider
from app.services.review_pipeline import _run_pass
from app.services.table_citations import has_citation_markers, validate_citations
from app.services.user_errors import to_user_message

logger = logging.getLogger(__name__)

# How many trailing manuscript blocks feed a continue-from-here prompt.
_APPEND_TAIL_BLOCKS = 6
# Size caps shared with the payload models (P3 review C4): the envelope enforces
# the SAME limits inside the bounded-retry loop, so an oversize reply retries /
# lands a durable error turn — never a post-bill ValueError at persist time.
from app.models.table import (  # noqa: E402
    MAX_APPEND_BLOCK_CHARS,
    MAX_APPEND_BLOCKS,
    MAX_SPAN_TEXT_CHARS,
)


# --- envelope validators (the JSON contract; a violation triggers the retry) --


def _strip_citation_markers(text: str, project_id: str) -> str:
    """Remove any ``[cite:doc:id]`` markers from prose that will be persisted as
    manuscript BODY on Accept.

    A citation chip is only meaningful in a chat / riff turn; a proposal's
    ``new_text`` / append ``new_blocks`` become manuscript prose when the writer
    accepts the slip, so a literal marker there is a leak (the observed bug: a
    ``[cite:canon:…]`` reached applied prose). We strip unconditionally
    (valid-or-not) and DISCARD the citations list — mirroring the chat leg
    (``table_pipeline``) and riff leg (``table_riff``), which strip before
    persisting, except those keep the citations for chip display and we don't.
    Empty ``known_ids`` is deliberate: we only need the strip, never validation.

    The fast-path keeps marker-free prose BYTE-IDENTICAL: if the text has neither
    a ``[cite:`` marker NOR a bare ``[<24-hex>]`` ObjectId, there is nothing to
    strip and it's returned untouched (never run through the whitespace tidy-up) —
    a writer's intentional spacing survives. Prose like ``[cite needed]`` (no
    colon) or a short ``[blk-1]`` is therefore left alone. The bare-ObjectId case
    (GW3.6 slice 1a) is included so a model that emits ``[69c6…]`` instead of a
    proper marker can't leak a raw ObjectId into applied manuscript prose."""
    if not has_citation_markers(text):
        return text
    clean, _ = validate_citations(text, project_id, {})
    return clean


def _validate_proposal_envelope(data: dict, matched_text: str,
                                project_id: str) -> dict:
    """Enforce the span-proposal contract: ``{label, new_text}``. A genuinely
    empty new_text is legal (a deletion); a newline, a no-op replacement, or a
    reply that is ONLY citation markers (strips to empty) is not. Citation
    markers are stripped — they must never reach applied manuscript prose."""
    if not isinstance(data, dict) or "new_text" not in data:
        raise ValueError("proposal output missing new_text")
    new_text = data["new_text"]
    if not isinstance(new_text, str):
        raise ValueError("new_text must be a string")
    if "\n" in new_text or "\r" in new_text:
        raise ValueError("new_text must not contain newline characters")
    # Strip citation markers BEFORE the length / no-op checks: the stripped text
    # is what gets persisted. A reply that was non-empty but is ONLY marker(s)
    # strips to empty — that's a garbled response, NOT a genuine deletion, so
    # reject it to retry (parity with the append leg, which rejects all-empty).
    stripped = _strip_citation_markers(new_text, project_id)
    if new_text and not stripped:
        raise ValueError("new_text was only a citation marker (no prose to apply)")
    new_text = stripped
    if len(new_text) > MAX_SPAN_TEXT_CHARS:
        raise ValueError(
            f"new_text exceeds {MAX_SPAN_TEXT_CHARS} characters — reply with a "
            "surgical replacement for the selection only"
        )
    if new_text == matched_text:
        raise ValueError("new_text is identical to the selection (no-op proposal)")
    label = str(data.get("label") or "Proposed edit").strip()[:200] or "Proposed edit"
    return {"label": label, "new_text": new_text}


def _validate_append_envelope(data: dict, project_id: str) -> dict:
    """Enforce the continue-from-here contract: ``{label, new_blocks}`` — a
    non-empty list of paragraph strings. Newline-containing blocks are split into
    separate paragraphs (``append_ai_blocks`` forbids ``\\n`` per block); the list
    is capped at :data:`MAX_APPEND_BLOCKS`. Citation markers are stripped per
    paragraph (they must never reach applied manuscript prose)."""
    if not isinstance(data, dict):
        raise ValueError("append output is not an object")
    blocks = data.get("new_blocks")
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("append output missing a non-empty new_blocks list")
    clean: List[str] = []
    for b in blocks:
        if not isinstance(b, str):
            raise ValueError("each new_blocks entry must be a string")
        for part in b.split("\n"):
            part = part.strip()
            if not part:
                continue
            # Strip citation markers, then re-check emptiness: a paragraph that
            # was only a marker vanishes rather than persisting as empty prose.
            part = _strip_citation_markers(part, project_id)
            if not part:
                continue
            if len(part) > MAX_APPEND_BLOCK_CHARS:
                raise ValueError(
                    f"a paragraph exceeds {MAX_APPEND_BLOCK_CHARS} characters — "
                    "reply with short paragraphs"
                )
            clean.append(part)
    if not clean:
        raise ValueError("append output produced no non-empty paragraphs")
    clean = clean[:MAX_APPEND_BLOCKS]
    label = str(data.get("label") or "Continuation").strip()[:200] or "Continuation"
    return {"label": label, "new_blocks": clean}


# --- helpers -----------------------------------------------------------------


def _first_manuscript_quote(author_turn: dict) -> Optional[dict]:
    """The first quote chip that names the MANUSCRIPT (a span proposal targets a
    manuscript span). Returns ``None`` when no quote names the manuscript — a
    concept/canon/letter quote is NOT a manuscript span (Group E): the fallback
    that returned the first quote regardless of doc routed a concept quote into a
    span proposal, where ``resolve_anchor`` against the manuscript falsely
    'moved' (or, worse, coincidentally matched and edited the WRONG document).
    A ``None`` here sends a Take down its append branch (which back-links the
    pitch_ref and works). A quote with no explicit ``doc`` counts as manuscript
    (back-compat with the chip default)."""
    quotes = list((author_turn or {}).get("quotes") or [])
    for q in quotes:
        if (q.get("doc") or "manuscript") == "manuscript":
            return q
    return None


def _persist_system_turn(project_id: str, job_id: str, author_seq: int,
                         message: str, *, moved: bool = False) -> dict:
    """Persist a durable ``system`` turn (honest failure / can't-do record) and
    return it. Carries ``reply_to`` so a retry can re-run the leg (a system turn
    is not a persona reply)."""
    payload = {"error": True, "reply_to": author_seq}
    if moved:
        payload["moved"] = True
    return table_service.append_ai_turn(
        project_id,
        seq=table_service.reserve_seq(project_id),
        speaker="system",
        text=message,
        job_id=job_id,
        payload=payload,
    )


def _generate_span(ctx, project_id: str, refreshed, instruction: str,
                   system_prompt: str, cache_prefix: Optional[str] = None):
    """Run the span-proposal generation pass (one bounded retry). Returns
    ``({label, new_text}, ledger_entry_id)``. Raises on provider/parse failure
    surviving the retry. ``cache_prefix`` (Component 1b) is the writer substrate,
    forwarded to the provider for prompt caching."""
    block_text = refreshed["block_text"]
    model, effort = model_routing_service.get_route("table.proposal")
    result, entry_id = _run_pass(
        get_provider(model=model, effort=effort),
        system_prompt,
        [{"role": "user", "content": build_proposal_user_prompt(
            block_text, refreshed["start"], refreshed["end"], instruction)}],
        workflow="table.proposal",
        project_id=project_id, job_id=ctx.job_id,
        validate=lambda d: _validate_proposal_envelope(
            d, refreshed["matched_text"], project_id),
        cache_prefix=cache_prefix,
    )
    return result, entry_id


# --- request-mode legs -------------------------------------------------------


def _run_span_proposal(ctx, project_id: str, author_turn: dict, request: dict,
                       *, project: dict, persona_ctx: dict) -> dict:
    author_seq = author_turn["seq"]
    quote = _first_manuscript_quote(author_turn)
    manuscript = document_service.get_or_create_manuscript(project_id) or {}
    live_blocks = manuscript.get("blocks", []) or []

    # Resolve the anchor against LIVE blocks BEFORE any provider call. Ambiguous
    # / moved / missing -> honest system turn, ZERO provider spend.
    anchor = resolve_anchor((quote or {}).get("text"), live_blocks) if quote else None
    if anchor is None:
        _persist_system_turn(
            project_id, ctx.job_id, author_seq,
            "The text you selected has moved or changed since you brought it to "
            "the table — select it again and I'll draft the edit.",
            moved=True,
        )
        return {"turns": [], "moved": True, "reply_to": author_seq}

    block = next(b for b in live_blocks if b["id"] == anchor.block_id)
    refreshed = {
        "block_id": anchor.block_id,
        "start": anchor.start,
        "end": anchor.end,
        "matched_text": anchor.matched_text,
        "block_text": block.get("text") or "",
    }

    seq = table_service.reserve_seq(project_id)
    ctx.emit("turn", {"speaker": "writer", "seq": seq, "state": "start",
                      "kind": "proposal"})
    try:
        # Persist INSIDE the same honest-error envelope (C4): a residual
        # validation surprise at persist time still lands a durable system turn,
        # never a raw post-bill crash.
        prop_prefix, prop_tail = proposal_system_prompt_split(project, ctx=persona_ctx)
        result, entry_id = _generate_span(
            ctx, project_id, refreshed,
            request.get("instruction") or author_turn.get("text") or "",
            prop_tail, cache_prefix=prop_prefix,
        )
        table_service.append_ai_turn(
            project_id, seq=seq, speaker="writer", text="", kind="proposal",
            ledger_entry_id=entry_id, job_id=ctx.job_id,
            payload={
                "label": result["label"],
                "block_id": refreshed["block_id"],
                "start": refreshed["start"],
                "end": refreshed["end"],
                "matched_text": refreshed["matched_text"],
                "new_text": result["new_text"],
                "state": "pending",
                "reply_to": author_seq,
            },
        )
        # A Take rides this leg: back-link the generated proposal onto its pitch
        # (the receipt's 'view proposal →' jump — Binding 5).
        if request.get("pitch_ref") is not None:
            table_service.record_pitch_proposal_seq(
                project_id, int(request["pitch_ref"]), seq)
    except Exception as exc:  # provider/parse/persist failure surviving the retry
        msg = to_user_message(exc)
        _persist_system_turn(project_id, ctx.job_id, author_seq, msg)
        raise RuntimeError(msg) from exc

    ctx.emit("turn", {"speaker": "writer", "seq": seq, "state": "end",
                      "kind": "proposal", "ledger_entry_id": entry_id})
    return {"turns": [seq], "reply_to": author_seq}


def _manuscript_tail(project_id: str) -> str:
    manuscript = document_service.get_or_create_manuscript(project_id) or {}
    blocks = manuscript.get("blocks", []) or []
    tail = blocks[-_APPEND_TAIL_BLOCKS:]
    return "\n\n".join((b.get("text") or "").strip() for b in tail if b.get("text"))


def _run_append_proposal(ctx, project_id: str, author_turn: dict, request: dict,
                         *, project: dict, persona_ctx: dict) -> dict:
    author_seq = author_turn["seq"]
    tail = _manuscript_tail(project_id)

    seq = table_service.reserve_seq(project_id)
    ctx.emit("turn", {"speaker": "writer", "seq": seq, "state": "start",
                      "kind": "append_proposal"})
    model, effort = model_routing_service.get_route("table.proposal")
    try:
        append_prefix, append_tail = append_system_prompt_split(project, ctx=persona_ctx)
        result, entry_id = _run_pass(
            get_provider(model=model, effort=effort),
            append_tail,
            [{"role": "user", "content": build_append_user_prompt(
                tail, request.get("instruction") or author_turn.get("text") or "")}],
            workflow="table.proposal",
            project_id=project_id, job_id=ctx.job_id,
            validate=lambda d: _validate_append_envelope(d, project_id),
            cache_prefix=append_prefix,
        )
        table_service.append_ai_turn(
            project_id, seq=seq, speaker="writer", text="", kind="append_proposal",
            ledger_entry_id=entry_id, job_id=ctx.job_id,
            payload={
                "label": result["label"],
                "new_blocks": result["new_blocks"],
                "state": "pending",
                "reply_to": author_seq,
            },
        )
        if request.get("pitch_ref") is not None:
            table_service.record_pitch_proposal_seq(
                project_id, int(request["pitch_ref"]), seq)
    except Exception as exc:
        msg = to_user_message(exc)
        _persist_system_turn(project_id, ctx.job_id, author_seq, msg)
        raise RuntimeError(msg) from exc

    ctx.emit("turn", {"speaker": "writer", "seq": seq, "state": "end",
                      "kind": "append_proposal", "ledger_entry_id": entry_id})
    return {"turns": [seq], "reply_to": author_seq}


def _run_revise_proposal(ctx, project_id: str, author_turn: dict, request: dict,
                         *, project: dict, persona_ctx: dict) -> dict:
    """Regenerate a prior slip (span OR continue-from-here) with the writer's
    feedback.

    Ordering (P3 review C1, binding): **generate FIRST** — the old slip is only
    superseded AFTER a new draft exists, so a provider failure leaves it exactly
    as it was (pending or declined) and a retry works. The supersede is still the
    atomic claim (pending|declined -> superseded, C2 — "Ask again" on a declined
    receipt is a real revise); losing it to a concurrent decision abandons the
    fresh draft with an honest system turn (billed but never a ghost slip)."""
    author_seq = author_turn["seq"]
    target_seq = request.get("target_seq")
    feedback = request.get("feedback") or author_turn.get("text") or ""

    target = table_service.get_turn(project_id, target_seq) if target_seq else None
    kind = (target or {}).get("kind")
    if target is None or kind not in ("proposal", "append_proposal"):
        _persist_system_turn(project_id, ctx.job_id, author_seq,
                             "That proposal is no longer available to revise.")
        return {"turns": [], "reply_to": author_seq}
    old = target.get("payload") or {}
    if old.get("state") not in ("pending", "declined"):
        _persist_system_turn(project_id, ctx.job_id, author_seq,
                             "That proposal was already decided, so there's nothing "
                             "to revise.")
        return {"turns": [], "reply_to": author_seq}

    new_seq = table_service.reserve_seq(project_id)
    ctx.emit("turn", {"speaker": "writer", "seq": new_seq, "state": "start",
                      "kind": kind})

    # --- 1. GENERATE first (failure leaves the old slip untouched) -----------
    if kind == "proposal":
        # Re-resolve the target span against the CURRENT manuscript (it may
        # have moved) BEFORE any provider call.
        manuscript = document_service.get_or_create_manuscript(project_id) or {}
        live_blocks = manuscript.get("blocks", []) or []
        anchor = resolve_anchor(old.get("matched_text"), live_blocks)
        if anchor is None:
            _persist_system_turn(
                project_id, ctx.job_id, author_seq,
                "The text this proposal edited has moved or changed — select it "
                "again and I'll draft a fresh edit.",
                moved=True,
            )
            return {"turns": [], "moved": True, "reply_to": author_seq}
        block = next(b for b in live_blocks if b["id"] == anchor.block_id)
        refreshed = {
            "block_id": anchor.block_id, "start": anchor.start, "end": anchor.end,
            "matched_text": anchor.matched_text,
            "block_text": block.get("text") or "",
        }
        instruction = (
            f"Revise your earlier edit. Your previous replacement was "
            f"{old.get('new_text')!r}. The writer's feedback: {feedback}"
        )
        try:
            prop_prefix, prop_tail = proposal_system_prompt_split(project, ctx=persona_ctx)
            result, entry_id = _generate_span(
                ctx, project_id, refreshed, instruction,
                prop_tail, cache_prefix=prop_prefix,
            )
        except Exception as exc:
            msg = to_user_message(exc)
            _persist_system_turn(project_id, ctx.job_id, author_seq, msg)
            raise RuntimeError(msg) from exc
        new_payload = {
            "label": result["label"],
            "block_id": refreshed["block_id"],
            "start": refreshed["start"],
            "end": refreshed["end"],
            "matched_text": refreshed["matched_text"],
            "new_text": result["new_text"],
            "state": "pending",
            "reply_to": author_seq,
        }
    else:  # append_proposal — regenerate the continuation with feedback
        tail = _manuscript_tail(project_id)
        old_blocks = "\n\n".join(old.get("new_blocks") or [])
        instruction = (
            f"Revise your earlier continuation. Your previous draft was:\n"
            f"{old_blocks}\n\nThe writer's feedback: {feedback}"
        )
        model, effort = model_routing_service.get_route("table.proposal")
        try:
            append_prefix, append_tail = append_system_prompt_split(project, ctx=persona_ctx)
            result, entry_id = _run_pass(
                get_provider(model=model, effort=effort),
                append_tail,
                [{"role": "user", "content": build_append_user_prompt(
                    tail, instruction)}],
                workflow="table.proposal",
                project_id=project_id, job_id=ctx.job_id,
                validate=lambda d: _validate_append_envelope(d, project_id),
                cache_prefix=append_prefix,
            )
        except Exception as exc:
            msg = to_user_message(exc)
            _persist_system_turn(project_id, ctx.job_id, author_seq, msg)
            raise RuntimeError(msg) from exc
        new_payload = {
            "label": result["label"],
            "new_blocks": result["new_blocks"],
            "state": "pending",
            "reply_to": author_seq,
        }

    # --- 2. SUPERSEDE the old slip (atomic; lost race abandons the draft) ----
    claimed = table_service.mark_proposal_superseded(project_id, target_seq, new_seq)
    if claimed is None:
        _persist_system_turn(project_id, ctx.job_id, author_seq,
                             "That proposal was decided while I was redrafting — "
                             "nothing was changed.")
        return {"turns": [], "reply_to": author_seq}

    # --- 3. PERSIST the new pending slip --------------------------------------
    try:
        table_service.append_ai_turn(
            project_id, seq=new_seq, speaker="writer", text="", kind=kind,
            ledger_entry_id=entry_id, job_id=ctx.job_id, payload=new_payload,
        )
    except Exception as exc:
        msg = to_user_message(exc)
        _persist_system_turn(project_id, ctx.job_id, author_seq, msg)
        raise RuntimeError(msg) from exc
    ctx.emit("turn", {"speaker": "writer", "seq": new_seq, "state": "end",
                      "kind": kind, "ledger_entry_id": entry_id})
    return {"turns": [new_seq], "reply_to": author_seq, "superseded": target_seq}


_MODES = {
    "proposal": _run_span_proposal,
    "append": _run_append_proposal,
    "revise": _run_revise_proposal,
}


def run_proposal_turn(ctx, project_id: str, author_turn: dict, request: dict,
                      *, project: dict, persona_ctx: dict) -> dict:
    """Dispatch a proposal request to its generation leg (span / append / revise).

    Idempotent under retry: if a slip already replied to this author turn (an
    earlier attempt persisted it), SKIP — no reserve, no provider call, no double
    bill. An unknown mode is an honest system turn, never a crash."""
    author_seq = author_turn["seq"]
    existing = table_service.find_reply(project_id, "writer", author_seq)
    if existing is not None:
        return {"turns": [existing["seq"]], "reply_to": author_seq, "skipped": True}

    mode = (request or {}).get("mode")
    leg = _MODES.get(mode)
    if leg is None:
        _persist_system_turn(project_id, ctx.job_id, author_seq,
                             "That request isn't something I can draft.")
        return {"turns": [], "reply_to": author_seq}
    return leg(ctx, project_id, author_turn, request,
               project=project, persona_ctx=persona_ctx)
