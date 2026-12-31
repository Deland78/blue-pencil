"""The ``table.turn`` job pipeline — GW3 Phase 2 "The Conversation", Task 4.

One POST to the desk, one job, but up to TWO provider calls: the Editor and the
Writer are two personas at the same table. ``addressed="both"`` runs the editor
leg THEN the writer leg inside a SINGLE job (one ``job_id``), streaming both
speakers' turns onto the same SSE event stream.

Execution model (binding decisions):

- **"Both" = one job, two calls.** The writer sees the editor's COMPLETED turn:
  the editor leg persists before the writer leg builds its prompt.
- **No interjection queue.** Each leg rebuilds thread history from Mongo
  IMMEDIATELY BEFORE its provider call, so an author turn persisted between the
  editor and writer legs naturally lands in the writer's prompt — no queue, no
  coordination, just a fresh read.
- **Seq discipline.** The AI turn's ``seq`` is RESERVED from the atomic counter
  at turn start (the ``turn start`` event carries it) and the turn is persisted
  under that exact seq; ``turn end`` is emitted ONLY AFTER the persist lands.

Provider failure is honest: a failing leg raises (the job fails), NOTHING is
persisted for that leg, and no ``turn end`` is emitted — the author's turn stays,
the failed ledger row keeps ``is_error``, and the writer sees a SANITIZED
sentence (never a raw provider string).

The provider is reached through the module-level :func:`get_provider` name so
tests can patch it (``setattr(table_pipeline, "get_provider", fake)``); every
call passes ``project_id`` + ``job_id`` so the ledger ties spend to the turn.
No billed calls in tests — the provider factory is monkeypatched with a fake.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Dict, List, Set

from app.core.database import db
from app.prompts.table_prompts import (
    concept_mode_preamble,
    editor_system_prompt_split,
    load_persona_context,
    quote_block,
    thread_context,
    writer_system_prompt_split,
)
from app.core.config import settings
from app.models.canon import FactStatus, SourceKind
from app.services import (
    canon_extraction,
    canon_service,
    concept_service,
    document_service,
    ledger,
    model_routing_service,
    review_service,
    table_service,
    voice_anchor_service,
)
from app.services.cancellation import JobCanceled
from app.services.job_progress import emit_progress
from app.services.provider_factory import get_provider
from app.services.stream_emitter import BatchedDeltaEmitter
from app.services.table_citations import CITABLE_DOCS, validate_citations
from app.services.user_errors import to_user_message

logger = logging.getLogger(__name__)

# Rough thread-history budget handed to ``thread_context`` (tokens, ~4 chars/token).
TABLE_HISTORY_BUDGET_TOKENS = 1500

# How many recent turns each leg pulls for its prompt history — a bounded tail
# read (list_turns_tail), NEVER the oldest-N head. thread_context then trims this
# window further to the token budget.
TABLE_HISTORY_TAIL = 40


def _load_project(project_id: str) -> dict:
    """Best-effort load of the project dict for the persona prompts.

    A non-ObjectId id (unit tests) or a missing/disconnected DB degrades to
    ``{}`` — the persona prompts still assemble (persona header + empty context),
    so a turn never fails just because the project row couldn't be read.
    """
    try:
        from bson import ObjectId

        if db.db is None:
            return {}
        return db.db.projects.find_one({"_id": ObjectId(project_id)}) or {}
    except Exception:
        logger.warning("Table turn: project load failed (non-fatal)", exc_info=True)
        return {}


def _known_ids(project_id: str, canon_block: str | None = None) -> Dict[str, Set[str]]:
    """Build the ``doc -> valid ref-id set`` map the citation validator checks.

    Keyed off :data:`table_citations.CITABLE_DOCS` (the ONE registry) so this map
    and the validator's allowed-doc set can never drift. Every load is best-effort
    (an empty set simply drops any such marker as unvalidated):

    - ``canon``: fact ids parsed from the SAME approved-canon block the persona
      prompt renders, so ``[cite:canon:<id>]`` validates iff the fact was in the
      model's context.
    - ``manuscript``: the current manuscript block ids.
    - ``concept``: the concept galley doc's block ids (its ``data-pid`` scheme).
    - ``letter``: the pids the latest review's letter renders (mirrors LetterDoc).
    - ``continuity``: empty for now (no citable continuity surface yet).
    """
    known: Dict[str, Set[str]] = {doc: set() for doc in CITABLE_DOCS}

    try:
        # Reuse the canon block already rendered for the persona prompts when the
        # caller passes it (kills a duplicate render); only re-render as a
        # fallback for direct/legacy callers that pass nothing.
        block = canon_block if canon_block is not None else (
            canon_service.render_canon_block(project_id) or ""
        )
        known["canon"] = canon_service.extract_fact_ids(block)
    except Exception:
        logger.warning("Table turn: canon id load failed (non-fatal)", exc_info=True)

    try:
        manuscript = document_service.get_or_create_manuscript(project_id) or {}
        known["manuscript"] = {
            b["id"] for b in manuscript.get("blocks", []) if b.get("id")
        }
    except Exception:
        logger.warning("Table turn: manuscript id load failed (non-fatal)", exc_info=True)

    try:
        concept = concept_service.get_concept(project_id) or {}
        known["concept"] = {
            b["id"] for b in concept.get("blocks", []) if b.get("id")
        }
        # Outline entries (beats) live on the SAME concept doc (GW3.5); their beat
        # ids are the citable outline pids, so [cite:outline:<id>] validates iff
        # the entry exists. Same read, same best-effort posture.
        known["outline"] = {
            b["id"] for b in concept.get("beats", []) if b.get("id")
        }
    except Exception:
        logger.warning("Table turn: concept/outline id load failed (non-fatal)",
                       exc_info=True)

    try:
        known["letter"] = review_service.latest_letter_pids(project_id)
    except Exception:
        logger.warning("Table turn: letter pid load failed (non-fatal)", exc_info=True)

    return known


def _concept_mode(quotes: list) -> bool:
    """Concept mode (GW3 P6 A3): the concept-framing preamble fires ONLY when every
    quote the turn brought is from the concept doc. A no-quote turn stays neutral
    (the ``bool(quotes)`` guard short-circuits the ``all([]) is True`` trap); any
    manuscript quote (or a mix) keeps normal manuscript behavior. Shared by the
    chat legs here and the riff legs (table_riff) so the predicate can't drift.

    Defense-in-depth: TableQuote.doc is a free-form string (not a Literal enum,
    unlike TableCitation.doc), so a client can send 'Concept'/'CONCEPT'/'concept '.
    Those still render as concept chips, so the trigger normalizes case + surrounding
    whitespace rather than exact-matching — while staying strict about the identity."""
    return bool(quotes) and all(
        str(q.get("doc") or "").strip().lower() == "concept" for q in quotes)


def concept_preamble_for(quotes: list) -> str:
    """The concept-mode framing to PREPEND to a persona system prompt for a turn
    carrying these quotes: ``concept_mode_preamble()`` + separator when every quote
    is from the concept doc (see :func:`_concept_mode`), else ``""``. Shared by the
    chat legs (here) and the riff legs (table_riff) so BOTH the trigger and how the
    preamble attaches stay in one place — the pitches leg can't silently drift to a
    different altitude than the prose legs."""
    return (concept_mode_preamble() + "\n\n") if _concept_mode(quotes) else ""


CANCELED_REPLY_TEXT = "You canceled it before it finished."


def run_table_turn(ctx, project_id: str, author_seq: int, addressed: str) -> dict:
    """Job target: run one desk turn, leaving a Retry behind if it is canceled.

    A cancel skips every ``except Exception`` handler, including the ones that
    post the failed-reply slip, so without this the thread just stops: a taken
    riff pitch, say, would be spent with no draft and no way to ask again. Every
    kind of turn (chat, proposal, riff) passes through here.
    """
    try:
        return _run_table_turn(ctx, project_id, author_seq, addressed)
    except JobCanceled:
        table_service.append_ai_turn(
            project_id,
            seq=table_service.reserve_seq(project_id),
            speaker="system",
            text=CANCELED_REPLY_TEXT,
            job_id=ctx.job_id,
            payload={"error": True, "reply_to": author_seq},
        )
        raise


def _run_table_turn(ctx, project_id: str, author_seq: int, addressed: str) -> dict:
    """Job target: run one desk turn (editor, writer, or both) for an author message.

    ``addressed`` is one of ``editor`` / ``writer`` / ``both``. Returns a summary
    ``{"turns": [<seq>...], "addressed": addressed}``. Raises on a provider failure
    (the job fails; the author turn stays untouched).
    """
    project = _load_project(project_id)

    # The author turn's quote chips + the galley doc the writer was working in at
    # send-time (``context_doc``) — read BEFORE the persona context so the concept
    # loads DOC-AWARE (concept tab → full concept; else a light excerpt). A direct
    # find_one (get_turn), not a transcript scan; degrades to [] / "manuscript".
    author_turn = table_service.get_turn(project_id, author_seq)
    author_quotes = list((author_turn or {}).get("quotes") or [])
    payload = (author_turn or {}).get("payload") or {}
    context_doc = payload.get("context_doc") or "manuscript"

    # Load canon + calibration + anchors + concept ONCE for the whole job (both
    # legs share it), instead of each persona prompt re-reading them. Best-effort —
    # never fatal. The concept is doc-aware (see context_doc above).
    try:
        persona_ctx = load_persona_context(project, context_doc)
    except Exception:
        logger.warning("Table turn: persona context load failed (non-fatal)",
                       exc_info=True)
        persona_ctx = {"rules": [], "examples": [], "anchors": [], "canon": "",
                       "concept": ""}

    # known_ids is best-effort context for citation validation — never fatal. The
    # canon fact-ids are parsed from the SAME canon block persona_ctx already
    # rendered, so no extra canon read happens here either.
    try:
        known_ids = _known_ids(project_id, canon_block=persona_ctx.get("canon", ""))
    except Exception:
        logger.warning("Table turn: known_ids build failed (non-fatal)", exc_info=True)
        # Keyed off the ONE registry (like _known_ids itself) so this fallback
        # can't drift — every citable doc present-and-empty, never missing a key.
        known_ids = {doc: set() for doc in CITABLE_DOCS}

    # Phase 3 verb dispatch: an author turn whose payload requests a slip
    # (Show me the fix / Continue from here / Revise…) routes the Writer leg
    # through proposal generation instead of a prose reply. The editor never runs
    # for a slip request — a proposal is a Writer artifact.
    request = payload.get("request")
    if request:
        # Phase 4: a riff request rides table.turn exactly like a proposal request
        # — same one-in-flight guard, SSE stream, interjection pickup, cost meter.
        if request.get("mode") == "riff":
            from app.services import table_riff

            return table_riff.run_riff(
                ctx, project_id, author_turn, request,
                project=project, persona_ctx=persona_ctx,
            )

        from app.services import table_proposals

        return table_proposals.run_proposal_turn(
            ctx, project_id, author_turn, request,
            project=project, persona_ctx=persona_ctx,
        )

    def _run_leg(speaker: str, workflow: str, system_prompt: str,
                 quotes_for_prompt: List[dict], cache_prefix: str | None = None) -> dict:
        # 0. Leg checkpoint (retry idempotence): if this persona already replied
        #    to THIS author turn (an earlier attempt of the same job persisted it),
        #    SKIP the leg entirely — no seq reserve, no provider call, no events,
        #    no double bill. Its existing seq flows into the summary. A durable-
        #    failure ``system`` turn is NOT a reply, so a failed leg re-runs.
        existing = table_service.find_reply(project_id, speaker, author_seq)
        if existing is not None:
            return existing
        # 1. Reserve the seq at turn start (the start event carries it).
        seq = table_service.reserve_seq(project_id)
        # 2. Announce the turn is starting. ``kind`` rides every turn event so the
        #    UI can show an honest per-leg state ("drafting a fix…" for a non-text
        #    leg); persona prose legs are kind="text".
        ctx.emit("turn", {"speaker": speaker, "seq": seq, "state": "start",
                          "kind": "text"})
        # 3. Rebuild history from Mongo NOW — any interjection persisted since the
        #    previous leg naturally appears here. A bounded tail read (recent N),
        #    never the oldest-N head; thread_context trims further to the budget.
        turns = table_service.list_turns_tail(project_id, limit=TABLE_HISTORY_TAIL)
        prefix = (quote_block(quotes_for_prompt) + "\n\n") if quotes_for_prompt else ""
        user_prompt = prefix + thread_context(turns, budget=TABLE_HISTORY_BUDGET_TOKENS)
        # 4. Route + provider (per-dispatch; Task 9 can override at the gate).
        model, effort = model_routing_service.get_route(workflow)
        provider = get_provider(model=model, effort=effort)
        # 5. Stream deltas, coalesced. Plain prose — no decoder.
        emitter = BatchedDeltaEmitter(ctx)
        resp = provider.chat(
            prompt=user_prompt,
            system_prompt=system_prompt,
            cache_prefix=cache_prefix,
            on_delta=emitter,
            workflow=workflow,
            project_id=project_id,
            job_id=ctx.job_id,
            allowed_tools=[],
            max_turns=1,
        )
        emitter.flush()
        # 6. Provider error → honest failure: persist a durable ``system`` turn
        #    carrying the SANITIZED message (so the desk shows what happened and a
        #    retry can re-run this leg — a system turn is not a reply), then raise.
        #    No persona turn is persisted, so find_reply won't checkpoint this leg.
        if getattr(resp, "is_error", False):
            msg = to_user_message(RuntimeError(resp.content or ""))
            table_service.append_ai_turn(
                project_id,
                seq=table_service.reserve_seq(project_id),
                speaker="system",
                text=msg,
                job_id=ctx.job_id,
                payload={"error": True, "reply_to": author_seq},
            )
            raise RuntimeError(msg)
        # 7. Validate + strip citations before persisting.
        clean_text, citations = validate_citations(
            resp.content or "", project_id, known_ids
        )
        # 8. Persist under the reserved seq, tagged with the author seq it replies
        #    to (the leg-checkpoint key for retry idempotence).
        eid = getattr(resp, "ledger_entry_id", None)
        # 8b. DM2: a successfully DELIVERED chat leg (editor/writer text) resolves
        #     its informational ledger row to ``accepted`` BEFORE the turn is
        #     persisted. A turn is not dismissable until it exists, so resolving
        #     accepted before persist closes the clobber window (a concurrent
        #     dismiss landing in a persist->resolve gap could otherwise be
        #     overwritten back to "accepted"), and the persist checkpoint below
        #     (an existing turn skips the whole leg on retry) now covers the
        #     accept resolve too. We are past the error check (step 6), so this
        #     leg is non-error by construction; a later dismiss still overrides
        #     it (Binding 3). Best-effort — never blocks.
        ledger.resolve_informational(eid, "accepted")
        stored = table_service.append_ai_turn(
            project_id,
            seq=seq,
            speaker=speaker,
            text=clean_text,
            citations=citations,
            ledger_entry_id=eid,
            job_id=ctx.job_id,
            payload={"reply_to": author_seq},
        )
        # 9. turn end ONLY AFTER the persist lands.
        ctx.emit("turn", {
            "speaker": speaker, "seq": seq, "state": "end", "kind": "text",
            "ledger_entry_id": getattr(resp, "ledger_entry_id", None),
        })
        return stored

    # Concept-mode framing (GW3 P6 A3) is prepended to the persona system prompt
    # for the prose chat legs only; the marker-based prompt monkeypatch in tests
    # stays untouched because we wrap the assembled string, not the builder.
    # UNION trigger (GW3.5): the framing fires when every brought quote is from the
    # concept doc (the existing quote trigger) OR the writer is on the concept tab
    # with NO quotes brought. The `not author_quotes` guard is load-bearing: if the
    # writer brought quotes, the quote-based trigger already decided — and forcing
    # concept-mode over a brought MANUSCRIPT quote would tell the personas NOT to do
    # the line-level edit the writer asked for (ultra review, #32).
    _preamble = concept_preamble_for(author_quotes)
    if context_doc == "concept" and not _preamble and not author_quotes:
        _preamble = concept_mode_preamble() + "\n\n"

    # Component 1b: split each persona prompt into its cacheable per-project
    # substrate (cache_prefix) and the persona tail (system_prompt). The
    # concept-mode preamble rides the TAIL, so the cached substrate stays
    # byte-identical between concept-mode and normal turns (one cache entry).
    turns_out: List[int] = []
    if addressed == "both":
        emit_progress(ctx, 1, 2, "editor replying")
    if addressed in ("editor", "both"):
        e_prefix, e_tail = editor_system_prompt_split(project, ctx=persona_ctx)
        stored = _run_leg("editor", "table.editor",
                          _preamble + e_tail,
                          author_quotes, cache_prefix=e_prefix)
        turns_out.append(stored["seq"])
    if addressed == "both":
        emit_progress(ctx, 2, 2, "writer replying")
    if addressed in ("writer", "both"):
        # The writer leg rebuilds history in step 3, so it sees the editor turn
        # just persisted above AND any author interjection landed in between.
        w_prefix, w_tail = writer_system_prompt_split(project, ctx=persona_ctx)
        stored = _run_leg("writer", "table.writer",
                          _preamble + w_tail,
                          author_quotes, cache_prefix=w_prefix)
        turns_out.append(stored["seq"])

    return {"turns": turns_out, "addressed": addressed}


def run_table_letter(ctx, project_id: str, review_id: str, depth: str,
                     basis: str = "manuscript") -> dict:
    """Job target: ask for a read FROM the table. Runs the existing review
    pipeline inner (``review_pipeline.run_review`` — the SAME letter generation
    the galley serves; its delta events stream the letter as it writes) and, on
    success, appends a ``letter`` turn referencing the persisted review so the
    desk shows a delivery card. reviews.py is untouched.

    ``basis`` (GW3.2 c1) is passed straight through to ``run_review``:
    ``"manuscript"`` (default, unchanged) or ``"concept"`` (a letter-only read of
    the concept doc).

    A review failure persists a durable ``system``-error turn (so the desk shows
    what happened) and re-raises — the job fails honestly, never dead air. The
    job is submitted with ``params={"source": "table"}`` so its ledger rows fold
    into the desk cost meter (``ledger.project_table_cost`` job_id join)."""
    from app.services import review_pipeline

    try:
        # ONE unconditional call — run_review takes basis positionally for both
        # readings (it defaults basis="manuscript"). The old manuscript/concept
        # fork was a needless branch that let the two paths drift.
        review_pipeline.run_review(ctx, project_id, review_id, depth, basis)
    except JobCanceled:
        # Canceled during the line comments, the letter is already written and
        # the review is "done": put its card on the table, then stop.
        review = review_service.get_review(review_id) or {}
        if review.get("status") == "done":
            _post_letter_card(ctx, project_id, review_id)
        raise
    except Exception as exc:
        msg = to_user_message(exc)
        table_service.append_ai_turn(
            project_id, seq=table_service.reserve_seq(project_id),
            speaker="system", text=msg, job_id=ctx.job_id,
            payload={"error": True})
        raise

    seq = _post_letter_card(ctx, project_id, review_id)
    return {"review_id": review_id, "letter_seq": seq}


def _post_letter_card(ctx, project_id: str, review_id: str) -> int:
    """Append the ``letter`` turn for a delivered review; returns its seq."""
    # Receipt data written AT CREATION (review G): the delivery card renders its
    # hook + note counts from the payload alone — no full review fetch per slip
    # (the full fetch happens only on Expand). Best-effort: a read hiccup leaves
    # them absent, never fails the delivered letter.
    hook = None
    note_counts = None
    try:
        review = review_service.get_review(review_id) or {}
        letter_md = review.get("letter_md") or ""
        for para in letter_md.split("\n"):
            line = para.strip().lstrip("#").strip()
            if line:
                hook = line[:400]
                break
        counts: Dict[str, int] = {}
        for issue in (review.get("anchored") or []) + (review.get("general_notes") or []):
            sev = str(issue.get("severity") or "note")
            counts[sev] = counts.get(sev, 0) + 1
        note_counts = counts
    except Exception:
        logger.warning("table letter: receipt-data read failed (non-fatal)",
                       exc_info=True)

    # Wire the letter row's ledger id onto the letter TURN (Phase 5, Binding 3)
    # so a dismiss can resolve + annotate it. A FRESH, independently-guarded read
    # — never reuse the receipt-data ``review`` above (it sits in a try that
    # swallows failures and may be unassigned).
    letter_eid = None
    try:
        fresh_review = review_service.get_review(review_id) or {}
        letter_eid = (fresh_review.get("ledger") or {}).get("letter")
    except Exception:
        logger.warning("table letter: ledger-id read failed (non-fatal)",
                       exc_info=True)

    seq = table_service.reserve_seq(project_id)
    ctx.emit("turn", {"speaker": "editor", "seq": seq, "state": "start",
                      "kind": "letter"})
    payload: dict = {"review_id": review_id}
    if hook is not None:
        payload["hook"] = hook
    if note_counts is not None:
        payload["note_counts"] = note_counts
    table_service.append_ai_turn(
        project_id, seq=seq, speaker="editor", text="", kind="letter",
        ledger_entry_id=letter_eid, job_id=ctx.job_id, payload=payload)
    ctx.emit("turn", {"speaker": "editor", "seq": seq, "state": "end",
                      "kind": "letter"})
    return seq


def _post_slip(ctx, project_id: str, kind: str, key: str, item: dict) -> bool:
    """Persist ONE fact/anchor approval slip — per-slip isolation (review E):
    a malformed item is logged and skipped, never dropping its siblings."""
    try:
        table_service.append_ai_turn(
            project_id, seq=table_service.reserve_seq(project_id),
            # the slip body IS turn.text (Group D) — carry the prose
            speaker="system", text=item.get("text") or "", kind=kind,
            job_id=ctx.job_id,
            payload={key: item.get("id"), "state": "proposed"})
        return True
    except Exception:
        logger.warning("post_accept: %s slip persist failed (non-fatal, skipped)",
                       kind, exc_info=True)
        return False


def _content_hash(text: str) -> str:
    """A stable content hash for extraction dedupe (source_ref + this)."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _step_canon_extraction(ctx, project_id: str, items: List[dict]) -> dict:
    """Batch enrichment step: canon-extract each drained item into ``fact`` slips.
    Per-item isolation; idempotent per (source_ref, content_hash). Each item may
    carry an explicit ``source_kind`` (post-accept items omit it → DRAFT).

    Returns ``{"facts": <slips posted>, "extracted": <items that ran a real
    extraction>, "deduped": <items skipped as already-done>}``. The extracted /
    deduped split lets a caller tell an ALREADY-COMMITTED no-op apart from a
    genuine run that found no durable facts (both post ``facts: 0``) — A4 review #4."""
    posted = 0
    extracted = 0
    deduped = 0
    for item in items:
        ref = item.get("ref") or ""
        text = item.get("text") or ""
        source_kind = item.get("source_kind") or SourceKind.DRAFT
        content_hash = _content_hash(text)
        # CLAIM before billing (atomic): two concurrent jobs for the same text →
        # one claims and extracts, the other skips (no double bill); distinct text
        # → both claim (both run). An edited section is a new key and re-claims.
        if not table_service.claim_post_accept_item(project_id, ref, content_hash):
            deduped += 1
            continue
        try:
            facts = canon_extraction.extract_facts(
                project_id, source_text=text,
                source_ref=ref, source_kind=source_kind,
                job_id=ctx.job_id)
            extracted += 1
            for f in facts:
                if _post_slip(ctx, project_id, "fact", "fact_id", f):
                    posted += 1
        except JobCanceled:
            # A cancel is a BaseException: release here too, or this text stays
            # claimed and every rerun skips it as already done.
            table_service.unmark_post_accept_item(project_id, ref, content_hash)
            raise
        except Exception:
            # Release the claim so a retry re-extracts (never a permanently lost
            # extraction); per-item, non-fatal.
            table_service.unmark_post_accept_item(project_id, ref, content_hash)
            logger.warning("post_accept: extraction failed for %r "
                           "(claim released, non-fatal)", ref, exc_info=True)
            continue
    return {"facts": posted, "extracted": extracted, "deduped": deduped}


def _step_voice_anchors(ctx, project_id: str) -> dict:
    """Finalizer enrichment step (R1): ONE voice-anchor proposing pass (DM6's
    trigger), gated by the word threshold (read via projection — never pull the
    whole manuscript). Returns ``{"anchors": <count posted>}``."""
    posted = 0
    doc = None
    if db.db is not None:
        doc = db.db.documents.find_one(
            {"project_id": project_id, "kind": "manuscript"},
            {"word_count": 1},
        )
    word_count = int((doc or {}).get("word_count", 0) or 0)
    if word_count >= settings.VOICE_PROPOSE_THRESHOLD:
        anchors = voice_anchor_service.propose_anchors(ctx, project_id)
        for a in anchors:
            if _post_slip(ctx, project_id, "anchor", "anchor_id", a):
                posted += 1
    return {"anchors": posted}


# R1 (P3 deferral): post-accept enrichment as two data-driven registries,
# preserving today's execution shape EXACTLY. BATCH steps run per drained batch
# INSIDE the drain loop (called with ``(ctx, project_id, items)``); FINALIZERS
# run ONCE after the queue is dry (called with ``(ctx, project_id)``). A future
# step is one tuple in the right list, not a hand-rolled try/except block.
ENRICHMENT_BATCH_STEPS = [("canon", _step_canon_extraction)]
ENRICHMENT_FINALIZERS = [("anchors", _step_voice_anchors)]


def run_post_accept(ctx, project_id: str) -> dict:
    """Best-effort ambient enrichment AFTER accepts committed (review E rework).

    Accepts COALESCE: each accept queues its ``{text, ref}`` on ``table_meta``
    and this ONE job drains the whole list (looping until empty, so items queued
    mid-run are still picked up). :data:`ENRICHMENT_BATCH_STEPS` run per drained
    batch (canon extraction -> ``fact`` slips, idempotent per source_ref); then
    :data:`ENRICHMENT_FINALIZERS` run once (the voice-anchor pass — DM6's
    trigger, above threshold only).

    Isolation is per-STEP and per-SLIP: one failing step is logged and its
    siblings still run; one malformed slip never drops its siblings; nothing here
    ever affects the already-committed accept (logged, no error turn — ambient
    enrichment).

    Residual (accepted): an item queued in the instant between this job's final
    drain and its terminal status is picked up by the NEXT accept's job.
    """
    results = {"facts": 0, "anchors": 0}

    # (a) drain loop — batch steps run per drained batch.
    while True:
        items = table_service.drain_post_accept_items(project_id)
        if not items:
            break
        for name, step in ENRICHMENT_BATCH_STEPS:
            try:
                for key, count in step(ctx, project_id, items).items():
                    results[key] = results.get(key, 0) + count
            except JobCanceled:
                # The batch is already off the queue. Put it back for the next
                # accept; finished items stay claimed, so they aren't re-billed.
                for item in items:
                    table_service.queue_post_accept_item(
                        project_id, item.get("text") or "", item.get("ref") or "")
                raise
            except Exception:
                logger.warning("post_accept: batch step %r failed (non-fatal)",
                               name, exc_info=True)

    # (b) finalizers run once after the queue is dry.
    for name, step in ENRICHMENT_FINALIZERS:
        try:
            for key, count in step(ctx, project_id).items():
                results[key] = results.get(key, 0) + count
        except Exception:
            logger.warning("post_accept: finalizer %r failed (non-fatal)",
                           name, exc_info=True)

    return results


def run_canon_extract(ctx, project_id: str, text: str,
                      source_kind: SourceKind, source_ref: str) -> dict:
    """Dedicated canon-extract job (GW3 P6 A4) for writer-selected text (#1
    pull-facts) and concept sections (#2 commit-section). Extracts PROPOSED facts
    and posts them as ``fact`` slips at the desk via the SAME `_step_canon_extraction`
    slip path — but, UNLIKE `run_post_accept`, runs NO voice-anchor finalizer (no
    extra billed pass). Idempotent per (source_ref, content_hash): re-extracting
    the SAME text no-ops; an edited section (stable ref, changed text) re-extracts."""
    return _step_canon_extraction(
        ctx, project_id,
        [{"text": text, "ref": source_ref, "source_kind": source_kind}],
    )


# --- canon crosscheck (GW 3.4 PR 2, §4.4/D5) ---------------------------------

# Longest a fact's text is echoed into the human slip summary before eliding.
_CROSSCHECK_FACT_CLIP = 80


def _clip_fact(text: str, limit: int = _CROSSCHECK_FACT_CLIP) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _crosscheck_basis(project_id: str) -> tuple[str, int]:
    """Assemble the whole story as one basis: the concept then the manuscript,
    each block's ``text`` joined with a blank line, under labeled headers. No
    numbering — the gate reads prose, not an outline. Returns ``(basis,
    story_word_count)`` where the count is of the STORY PROSE ONLY — the
    ``## Concept`` / ``## Manuscript`` header tokens are structural and must NOT
    count toward the MIN_WORDS skip threshold (else a 96-word story slips past)."""
    concept = concept_service.get_concept(project_id) or {}
    manuscript = document_service.get_or_create_manuscript(project_id) or {}
    concept_text = "\n\n".join(
        (b.get("text") or "") for b in (concept.get("blocks") or []))
    manuscript_text = "\n\n".join(
        (b.get("text") or "") for b in (manuscript.get("blocks") or []))
    basis = f"## Concept\n{concept_text}\n\n## Manuscript\n{manuscript_text}"
    word_count = len(f"{concept_text} {manuscript_text}".split())
    return basis, word_count


def _post_continuity_slip(ctx, project_id: str, fact_id: str, fact_text: str,
                          outcome: str, summary: str, report: dict) -> dict:
    """Persist ONE read-only ``continuity`` slip at the desk and return the job
    result. The slip's prose IS ``turn.text`` (so it enters thread_context as a
    one-line note); the structured detail rides ``payload`` for the card."""
    seq = table_service.reserve_seq(project_id)
    table_service.append_ai_turn(
        project_id, seq=seq, speaker="system", text=summary, kind="continuity",
        job_id=ctx.job_id,
        payload={"fact_id": fact_id, "fact_text": fact_text,
                 "outcome": outcome, "report": report})
    return {
        "outcome": outcome,
        "facts_checked": report.get("facts_checked", 0),
        "flags": report.get("flags", []),
        "ambiguous": report.get("ambiguous", []),
    }


def run_canon_crosscheck(ctx, project_id: str, fact_id: str) -> dict:
    """Crosscheck ONE approved canon fact against the whole story (concept +
    manuscript), repair OFF, and land the result as a read-only ``continuity``
    slip at the desk (GW 3.4 PR 2).

    Four outcomes, exactly one slip each:

    * ``skipped_gone`` — the fact is no longer approved (retired/edited/unknown)
      at run time. NO provider call.
    * ``skipped_short`` — too little story to check (basis under the gate's
      MIN_WORDS). NO provider call — detected BEFORE the gate.
    * ``conflicts`` — the gate found clear and/or ambiguous contradictions.
    * ``clean`` — the gate checked the fact and found nothing.

    Spend (only on the conflicts/clean paths) rides ``continuity.verify`` with
    ``ctx.job_id`` — the gate's existing attribution. No new billed workflow id.
    """
    from app.services.continuity_gate import MIN_WORDS, run_gate

    fact = canon_service.get_fact(fact_id)
    if fact is None or fact.get("status") != FactStatus.APPROVED.value:
        return _post_continuity_slip(
            ctx, project_id, fact_id, (fact or {}).get("text", ""),
            "skipped_gone",
            "That fact is no longer in canon — nothing to check.", {})

    fact_text = fact.get("text", "")
    basis, word_count = _crosscheck_basis(project_id)
    if word_count < MIN_WORDS:
        return _post_continuity_slip(
            ctx, project_id, fact_id, fact_text, "skipped_short",
            "Not enough story to check yet — write more, then crosscheck.", {})

    result = run_gate(project_id, basis, fact_ids=[fact_id], repair=False,
                      job_id=ctx.job_id)
    report = result.report
    if report.facts_checked == 0:
        # The fact was APPROVED at the top check but was retired/edited between
        # then and the gate's own re-read (a narrow TOCTOU): it resolved to an
        # empty scope, so nothing was actually checked. Honest outcome is
        # skipped_gone, NOT a reassuring "clean — no conflicts".
        return _post_continuity_slip(
            ctx, project_id, fact_id, fact_text, "skipped_gone",
            "That fact is no longer in canon — nothing to check.", {})
    report_dict = report.model_dump()
    conflict_count = len(report.flags) + len(report.ambiguous)
    clip = _clip_fact(fact_text)
    if conflict_count:
        plural = "s" if conflict_count != 1 else ""
        summary = (f"Crosschecked ‘{clip}’ against the story — "
                   f"{conflict_count} possible conflict{plural} to review below.")
        return _post_continuity_slip(ctx, project_id, fact_id, fact_text,
                                     "conflicts", summary, report_dict)
    summary = (f"Crosschecked ‘{clip}’ against the story — no conflicts "
               f"(checked against {word_count:,} words).")
    return _post_continuity_slip(ctx, project_id, fact_id, fact_text,
                                 "clean", summary, report_dict)
