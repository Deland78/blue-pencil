"""The riff leg engine — GW3 Phase 4 "The Riff" (Task 7).

A riff is the two personas kicking a marked selection around: RIFF_ROUNDS rounds
of (editor, writer) prose legs, then one pitches leg that distills the exchange
into ≤3 decideable pitch slips. One SEGMENT = 3 provider calls MAX (2 legs + 1
pitches) since GW3.1 #3 — a single Editor→Writer round then yield to the user
(who continues via Steer/"your turn", a NEW segment). No completion sentinel, no
unbounded loop.

Two hard guards are designed in STRUCTURALLY (not patched):

- **Per-segment budgets (the develop-starvation lesson).** A Steer starts a NEW
  segment with its OWN full budget — budgets are per-segment because every leg is
  keyed by ``(root, segment, leg)``. ``run_riff`` never looks at an earlier
  segment's leg count, so a continuation can never be starved.
- **Leg-indexed retry checkpoints (the double-bill guard).** ``find_reply`` can't
  checkpoint a riff leg (the same speaker appears twice per segment), so each leg
  is checkpointed by its ``(root, segment, leg)`` triple. A retried job re-runs
  ONLY un-persisted legs — never re-billing a leg whose turn already landed. The
  pitches leg is checkpointed by "any pitch row for this segment exists".

The provider is reached via the module-level :func:`get_provider` name so tests
patch it (``setattr(table_riff, "get_provider", fake)``); every call passes
``allowed_tools=[]`` + ``max_turns=1``. No billed calls in tests.
"""
from __future__ import annotations

import logging
from typing import Optional

from app.prompts.table_prompts import (
    build_riff_user_prompt,
    riff_editor_prompt_split,
    riff_pitches_prompt_split,
    riff_writer_prompt_split,
    validate_riff_pitches_envelope,
)
from app.services import model_routing_service, table_service
from app.services.job_progress import emit_progress
from app.services.provider_factory import get_provider
from app.services.review_pipeline import _run_pass
from app.services.stream_emitter import BatchedDeltaEmitter
from app.services.table_citations import validate_citations
from app.services.user_errors import to_user_message

logger = logging.getLogger(__name__)

# One riff segment = RIFF_ROUNDS rounds of (editor, writer) + one pitches leg.
# RIFF_ROUNDS=1 (GW3.1 #3): one Editor→Writer round, then pitches, then the user
# is back in the loop (Editor→Writer→User→repeat). Continuation is a NEW segment
# via the Steer/"your turn" path, which carries its own full budget.
RIFF_ROUNDS = 1
LEG_ORDER = [("editor", "table.riff.editor"), ("writer", "table.riff.writer")]

# The SAME bounded-tail history budget the table.turn pipeline uses (imported, not
# re-declared — M dedup), so a fresh read per leg lets a steer/interjection
# persisted between legs land naturally in the next leg's prompt (the interjection
# invariant). table_pipeline does not import this module at top, so no cycle.
from app.services.table_pipeline import (  # noqa: E402
    TABLE_HISTORY_BUDGET_TOKENS as _HISTORY_BUDGET_TOKENS,
    TABLE_HISTORY_TAIL as _HISTORY_TAIL,
    concept_preamble_for,
)


def _persist_error_turn(ctx, project_id: str, author_seq: int, exc: Exception) -> str:
    """Persist a durable ``system`` error turn (sanitized — never a raw provider
    string) so the desk shows what happened and a retry can resume the job.

    ``reply_to`` is the JOB's author turn (B1): for segment 1 this is the riff
    root; for a steer continuation it is the STEER turn (which carries the
    ``{mode:riff, segment:n+1, reply_to:root}`` request), so the desk's Retry —
    a ``/reply`` on the errored turn — re-runs the RIGHT segment instead of
    silently re-defaulting to segment 1."""
    msg = to_user_message(exc)
    table_service.append_ai_turn(
        project_id, seq=table_service.reserve_seq(project_id),
        speaker="system", text=msg, job_id=ctx.job_id,
        payload={"error": True, "reply_to": author_seq})
    return msg


def _run_riff_leg(ctx, project_id: str, speaker: str, workflow: str,
                  root_seq: int, segment: int, leg: int, author_seq: int, *,
                  selection_quotes: list, persona_ctx: dict, project: dict,
                  known_ids: dict, concept_preamble: str = "") -> None:
    """One prose leg: reserve seq → turn start → rebuild history fresh → provider
    (streamed) → on error persist a durable system turn + raise (retry resumes
    here) → validate/strip citations → persist the leg under its ``(root, segment,
    leg)`` payload → turn end."""
    seq = table_service.reserve_seq(project_id)
    ctx.emit("turn", {"speaker": speaker, "seq": seq, "state": "start", "kind": "riff"})

    turns = table_service.list_turns_tail(project_id, limit=_HISTORY_TAIL)
    user_prompt = build_riff_user_prompt(selection_quotes, turns,
                                         budget=_HISTORY_BUDGET_TOKENS)
    # Component 1b: substrate-first split; the concept preamble rides the TAIL so
    # the cached substrate stays byte-identical across concept/normal riffs.
    prefix, tail = (riff_editor_prompt_split(project, ctx=persona_ctx)
                    if speaker == "editor"
                    else riff_writer_prompt_split(project, ctx=persona_ctx))
    system_prompt = concept_preamble + tail

    model, effort = model_routing_service.get_route(workflow)
    provider = get_provider(model=model, effort=effort)
    emitter = BatchedDeltaEmitter(ctx)
    resp = provider.chat(
        prompt=user_prompt, system_prompt=system_prompt, cache_prefix=prefix,
        on_delta=emitter,
        workflow=workflow, project_id=project_id, job_id=ctx.job_id,
        allowed_tools=[], max_turns=1)
    emitter.flush()

    if getattr(resp, "is_error", False):
        msg = _persist_error_turn(ctx, project_id, author_seq,
                                  RuntimeError(resp.content or ""))
        raise RuntimeError(msg)

    # K4: the riff prompts INVITE [cite:doc:id] markers, so run the SAME validate/
    # strip pass the prose legs use — markers become chips, never literal text.
    clean_text, citations = validate_citations(resp.content or "", project_id, known_ids)
    table_service.append_ai_turn(
        project_id, seq=seq, speaker=speaker, text=clean_text,
        kind="riff", citations=citations,
        ledger_entry_id=getattr(resp, "ledger_entry_id", None),
        job_id=ctx.job_id,
        payload={"reply_to": root_seq, "segment": segment, "leg": leg})
    ctx.emit("turn", {"speaker": speaker, "seq": seq, "state": "end", "kind": "riff",
                      "ledger_entry_id": getattr(resp, "ledger_entry_id", None)})


def _run_pitches_leg(ctx, project_id: str, root_seq: int, segment: int,
                     author_seq: int, *, selection_quotes: list, persona_ctx: dict,
                     project: dict, known_ids: dict, concept_preamble: str = "") -> None:
    """The pitches leg (Group A — atomic): ONE billed distill call whose validated
    ≤3-pitch set is persisted as an ENVELOPE first, then fanned out into
    individual ``riff_pitch`` turns (each carrying the SAME ``ledger_entry_id`` —
    one call, one row; Binding 4's sticky-outcome rule exists because of this).

    Retry-safe with no re-bill and no silent loss: the envelope is the checkpoint
    (present → skip the provider), and the fan-out is per-index idempotent
    (``find_riff_pitch_at`` heals only the missing rows). The whole fan-out is
    inside the try, so a mid-loop failure persists a durable system turn (it was
    OUTSIDE the try before — a crash between pitch 1 and 2 left NO error turn)."""
    # Checkpoint 1 — the envelope. Absent AND some legacy pitch rows already exist
    # (pre-A run) → never re-bill; heal nothing (they carry no index).
    env = table_service.get_riff_pitches_envelope(project_id, root_seq, segment)
    first_seq: Optional[int] = None
    if env is None:
        if table_service.find_riff_pitches(project_id, root_seq, segment):
            return
        turns = table_service.list_turns_tail(project_id, limit=_HISTORY_TAIL)
        user_prompt = build_riff_user_prompt(selection_quotes, turns,
                                             budget=_HISTORY_BUDGET_TOKENS)
        # Component 1b: substrate cached; concept preamble on the tail.
        pitches_prefix, pitches_tail = riff_pitches_prompt_split(project, ctx=persona_ctx)
        system_prompt = concept_preamble + pitches_tail
        model, effort = model_routing_service.get_route("table.riff.pitches")
        provider = get_provider(model=model, effort=effort)
        # K6: the distill call is silent for its whole (multi-second) duration, so
        # the desk looked hung between leg 4 and the first pitch. Open the first
        # pitch's row NOW (its real, pre-reserved seq) as an honest in-flight
        # signal; it fills in when the pitch persists below (and reconciles cleanly
        # — on failure the stream freezes it like any interrupted leg).
        first_seq = table_service.reserve_seq(project_id)
        ctx.emit("turn", {"speaker": "editor", "seq": first_seq, "state": "start",
                          "kind": "riff_pitch"})
        try:
            pitches, entry_id = _run_pass(
                provider, system_prompt,
                [{"role": "user", "content": user_prompt}],
                workflow="table.riff.pitches", project_id=project_id,
                job_id=ctx.job_id, validate=validate_riff_pitches_envelope,
                cache_prefix=pitches_prefix)
        except Exception as exc:
            msg = _persist_error_turn(ctx, project_id, author_seq, exc)
            raise RuntimeError(msg) from exc
        # Durable BEFORE any fan-out: the billed result is now recoverable.
        env = table_service.save_riff_pitches_envelope(
            project_id, root_seq, segment, pitches, entry_id)

    pitches = list(env.get("pitches") or [])
    entry_id = env.get("ledger_entry_id")
    count = len(pitches)
    # Checkpoint 2 — per-index fan-out (idempotent heal), wrapped so a mid-loop
    # failure lands a durable error turn (the loop was outside the try before).
    try:
        for i, pitch in enumerate(pitches):
            if table_service.find_riff_pitch_at(project_id, root_seq, segment, i) is not None:
                continue
            # K4: strip/validate citation markers on the pitch text too.
            clean_text, citations = validate_citations(
                pitch["text"], project_id, known_ids)
            if i == 0 and first_seq is not None:
                seq = first_seq  # already announced above (the K6 in-flight row)
            else:
                seq = table_service.reserve_seq(project_id)
                ctx.emit("turn", {"speaker": "editor", "seq": seq, "state": "start",
                                  "kind": "riff_pitch"})
            table_service.append_ai_turn(
                project_id, seq=seq, speaker="editor", text=clean_text,
                kind="riff_pitch", citations=citations, ledger_entry_id=entry_id,
                job_id=ctx.job_id,
                payload={"label": pitch["label"], "text": clean_text,
                         "reply_to": root_seq, "segment": segment,
                         "state": "pending", "pitch_index": i, "count": count})
            ctx.emit("turn", {"speaker": "editor", "seq": seq, "state": "end",
                              "kind": "riff_pitch", "ledger_entry_id": entry_id})
    except Exception as exc:
        msg = _persist_error_turn(ctx, project_id, author_seq, exc)
        raise RuntimeError(msg) from exc


def run_riff(ctx, project_id: str, author_turn: dict, request: dict, *,
             project: dict, persona_ctx: dict) -> dict:
    """Job target (dispatched from ``run_table_turn`` when ``request.mode ==
    'riff'``): run one riff SEGMENT. ``request`` carries the optional ``segment``
    (default 1 for the initial riff; a steer submits the next) and ``reply_to``
    (the riff root author seq; defaults to this author turn). The kicked-around
    selection is the ROOT turn's quote chips, so a segment-2 continuation riffs on
    the same span. Raises on a leg failure (the job fails; a retry resumes at the
    un-persisted leg)."""
    segment = int(request.get("segment", 1))
    root_seq = int(request.get("reply_to", author_turn["seq"]))
    # The JOB's author turn (B1): error turns reply here so Retry re-runs THIS
    # segment. For segment 1 it coincides with the root; for a steer it's the
    # steer turn that carries the continuation request.
    author_seq = int(author_turn["seq"])
    root_turn = table_service.get_turn(project_id, root_seq) or author_turn
    selection_quotes = list((root_turn or {}).get("quotes") or [])

    # Concept mode (GW3 P6 A3) applies to the riff too: when the ROOT selection is
    # all-concept quotes, prepend the concept-framing preamble to every leg's system
    # prompt so the personas riff at concept altitude, not manuscript altitude. Uses
    # the SAME applicator as the chat legs so trigger + attachment can't drift.
    concept_preamble = concept_preamble_for(selection_quotes)

    # K4: build the citation known-ids ONCE for the whole segment (reusing the
    # canon block persona_ctx already rendered). Best-effort — an empty map simply
    # drops any [cite:] marker as unvalidated.
    try:
        from app.services.table_pipeline import _known_ids

        known_ids = _known_ids(project_id, canon_block=persona_ctx.get("canon", ""))
    except Exception:
        logger.warning("riff: known_ids build failed (non-fatal)", exc_info=True)
        known_ids = {}

    steps = RIFF_ROUNDS * len(LEG_ORDER) + 1  # the legs, then the pitches
    leg = 0
    for _round in range(RIFF_ROUNDS):
        for speaker, workflow in LEG_ORDER:
            leg += 1
            if table_service.find_riff_leg(project_id, root_seq, segment, leg):
                continue  # retry checkpoint: never re-run, never re-bill (DM2)
            emit_progress(ctx, leg, steps, f"{speaker} riffing")
            _run_riff_leg(ctx, project_id, speaker, workflow, root_seq, segment, leg,
                          author_seq, selection_quotes=selection_quotes,
                          persona_ctx=persona_ctx, project=project,
                          known_ids=known_ids, concept_preamble=concept_preamble)

    emit_progress(ctx, steps, steps, "shaping the pitches")
    _run_pitches_leg(ctx, project_id, root_seq, segment, author_seq,
                     selection_quotes=selection_quotes, persona_ctx=persona_ctx,
                     project=project, known_ids=known_ids,
                     concept_preamble=concept_preamble)

    return {"riff": {"root": root_seq, "segment": segment}}
