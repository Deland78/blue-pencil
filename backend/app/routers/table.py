"""Desk (table) API — GW3 Phase 1 "The Desk" (Task 2) + Phase 2 wiring (Task 5).

The HTTP surface for a project's desk transcript, mounted under
``/projects/{project_id}/table``.

A **thin** layer over ``table_service`` — it owns only HTTP translation, never
business logic:

* author message append (speaker=author, kind=text),
* ``ValueError`` (blank text / quote-cap) -> 422,
* rehydration read (ascending turns, ``after_seq`` cursor, empty list — never 404),
* ``_id`` -> ``id`` in responses (service already does this).

Phase 2 wires the conversation:

* ``POST /turns`` still persists the author turn, then — only when the turn is
  ``addressed`` to editor/writer/both — submits a ``table.turn`` background job
  and returns ``{"turn": <author turn>, "job_id": <id or None>}``.
* ``POST /interject`` is a semantic alias for a plain author turn (used while a
  job is streaming); it persists like ``/turns`` but returns the stored turn.
* ``GET /cost`` reports the running desk spend for the project's ``table.%``
  ledger rows (``{"total_usd", "ai_calls"}`` — ai_calls counts provider calls).

All handlers are sync ``def`` — the app uses sync PyMongo throughout.
"""
from __future__ import annotations

import logging
from typing import List, Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.database import db
from app.models.table import TableQuote
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import (
    canon_service,
    concept_service,
    document_service,
    ledger,
    ledger_annotations_service,
    review_service,
    table_decisions,
    table_service,
    voice_anchor_service,
)
from app.services.document_service import StaleFixError
from app.services.job_service import (
    JobInFlightError,
    has_running_job,
    has_running_table_job,
    submit_job,
)
from app.services.project_helpers import get_project_or_404
from app.services.user_errors import to_user_message

logger = logging.getLogger(__name__)


def _guard_one_in_flight(project_id: str) -> None:
    """One desk job per project: 409 (with the running job id, so the client can
    re-attach) while a ``table.turn`` job OR a table-sourced ``review`` job (an
    ask-for-a-read letter — P3 review G, both directions guarded) is queued/
    running. The staleness self-heal lives in :func:`job_service.has_running_job`
    — a dead-server orphan never wedges this."""
    running = has_running_table_job(project_id)
    if running:
        raise HTTPException(status_code=409, detail={
            "message": "A table turn is already in progress for this project — "
                       "re-attach to it instead of starting another.",
            "job_id": running,
        })
    letter = has_running_job(project_id, "review", {"params.source": "table"})
    if letter:
        raise HTTPException(status_code=409, detail={
            "message": "The editor is writing you a letter — wait for it to "
                       "arrive before starting another turn.",
            "job_id": letter,
        })


def _submit_table_turn(project_id: str, author_seq: int, addressed: str) -> str:
    """Submit the ``table.turn`` job for an author turn; returns the job id.

    Shared by POST /turns and POST /turns/{seq}/reply — both run the SAME target
    (``run_table_turn`` against the existing author turn + its addressee). The
    import is inside the target to avoid an import-time cycle (table_pipeline
    imports services that import this module), mirroring reviews.py."""
    def target(ctx):
        from app.services.table_pipeline import run_table_turn

        return run_table_turn(ctx, project_id, author_seq, addressed)

    # exclusive=True (C5): the atomic one-active-``table.turn``-per-project backstop
    # behind the check-then-act _guard_one_in_flight — a double-clicked riff / two
    # tabs that both slip past the guard get a DuplicateKey → JobInFlightError, not
    # two concurrent 5-call riffs.
    return submit_job(
        "table.turn", target, project_id=project_id,
        params={"project_id": project_id, "author_seq": author_seq,
                "addressed": addressed},
        exclusive=True,
    )


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])


class TurnProposalRequest(BaseModel):
    """A structured slip request riding an author turn (the Phase-3 verbs):
    ``mode`` is ``proposal`` (a span diff drafted from the quoted selection) or
    ``append`` (continue from here). ``revise`` is NOT accepted at this surface —
    it has its own endpoint that atomically checks the target slip is still
    pending. ``extra='forbid'`` so an unknown field (or a smuggled mode) is a
    422, never a stored request."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["proposal", "append", "riff"]


class AppendTurnRequest(BaseModel):
    text: str
    # Typed quote chips: FastAPI validates each against TableQuote (extra='forbid',
    # non-null text <=2000, doc/block_id length caps) so a malformed quote is a 422
    # before it can reach the service or the store.
    quotes: Optional[List[TableQuote]] = None
    addressed: Optional[str] = None
    # Phase 3: a structured slip request — the table.turn job routes the Writer
    # leg through proposal generation instead of a prose reply.
    request: Optional[TurnProposalRequest] = None
    # GW3.5: the galley doc the writer is working in at send-time. Makes the
    # persona context doc-aware (concept tab → full concept). Absent → manuscript.
    context_doc: Optional[Literal["manuscript", "concept"]] = None


def _project_or_404(project_id: str, current_user: User = Depends(get_current_user)) -> str:
    """Resolve + authorize the project; 404 if it doesn't exist for this user."""
    get_project_or_404(project_id, current_user.id)
    return project_id


def _persist_author_turn(project_id: str, body: AppendTurnRequest) -> dict:
    """Shared author-turn persist for /turns and /interject — identical caps and
    422 translation. model_dump at the boundary keeps the store/wire quote shape
    exactly ``{doc, block_id, text}`` for well-formed input."""
    quotes = [q.model_dump() for q in body.quotes] if body.quotes else None
    request = body.request.model_dump() if body.request is not None else None
    try:
        return table_service.append_author_turn(
            project_id, body.text, quotes=quotes, addressed=body.addressed,
            request=request, context_doc=body.context_doc,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/turns")
def append_turn(project_id: str, body: AppendTurnRequest,
                _pid: str = Depends(_project_or_404)):
    """Persist the author turn, then — only when it is addressed to a persona —
    submit the ``table.turn`` job that runs the editor/writer leg(s). Returns
    ``{"turn": <author turn>, "job_id": <id or None>}``; the author turn is
    persisted regardless of whether a job was submitted."""
    # One-turn-in-flight guard (only when a persona is addressed): reject BEFORE
    # persisting, so a busy desk doesn't accrue orphan author turns. A plain
    # (unaddressed) note or an /interject is never blocked.
    if body.addressed in ("editor", "writer", "both"):
        _guard_one_in_flight(project_id)

    turn = _persist_author_turn(project_id, body)

    job_id: Optional[str] = None
    if body.addressed in ("editor", "writer", "both"):
        # Submit-failure honesty: the author turn IS persisted. If the job can't
        # start, NEVER roll the turn back — return job_id=None so the client can
        # show a "reply couldn't start" affordance (and retry via /reply). The
        # raw exception is logged; the caller never sees it.
        try:
            job_id = _submit_table_turn(project_id, turn["seq"], body.addressed)
        except Exception:
            logger.error("table.turn submit failed for project %s seq %s",
                         project_id, turn["seq"], exc_info=True)
            job_id = None

    return {"turn": turn, "job_id": job_id}


@router.post("/turns/{author_seq}/reply")
def reply_turn(project_id: str, author_seq: int,
               _pid: str = Depends(_project_or_404)):
    """Re-submit the ``table.turn`` job against an EXISTING author turn — the
    retry affordance when the original submit failed (or the client wants to
    re-run the personas). 404 if no turn carries that seq, 422 if that turn has
    no addressee to reply as. Returns ``{"job_id": <id>}``. A submit failure is a
    503 with a SANITIZED detail (never a raw provider/SDK string)."""
    turn = table_service.get_turn(project_id, author_seq)
    if turn is None:
        raise HTTPException(status_code=404,
                            detail="no turn found with that seq")
    addressed = turn.get("addressed")
    if addressed not in ("editor", "writer", "both"):
        raise HTTPException(status_code=422,
                            detail="that turn has no addressee to reply as")

    # Same one-turn-in-flight guard: don't start a second concurrent turn.
    _guard_one_in_flight(project_id)

    try:
        job_id = _submit_table_turn(project_id, author_seq, addressed)
    except JobInFlightError as busy:
        raise HTTPException(status_code=409, detail={
            "message": "A table turn is already in progress for this project — "
                       "re-attach to it instead of starting another.",
            "job_id": busy.job_id})
    except Exception as exc:
        logger.error("table.turn reply submit failed for project %s seq %s",
                     project_id, author_seq, exc_info=True)
        raise HTTPException(status_code=503, detail=to_user_message(exc))

    return {"job_id": job_id}


@router.post("/interject")
def interject(project_id: str, body: AppendTurnRequest,
              _pid: str = Depends(_project_or_404)):
    """Append a NORMAL author turn while a job is streaming — a semantic alias
    for ``/turns`` (same caps, same 422s) that submits NO job and returns the
    stored turn directly. The next leg's fresh history read picks it up.

    A structured slip ``request`` is REJECTED here (P3 review J): interject
    never submits a job, so a request would persist as an orphan nothing ever
    generates from — honest 422, use /turns instead."""
    if body.request is not None:
        raise HTTPException(
            status_code=422,
            detail="an interjection can't carry a proposal request — post it "
                   "as a normal turn instead")
    return _persist_author_turn(project_id, body)


# --- Phase 5: dismiss an informational turn (chat leg or letter) -------------


class DismissRequest(BaseModel):
    reason: Optional[str] = None


@router.post("/turns/{seq}/dismiss")
def dismiss_turn(project_id: str, seq: int, body: DismissRequest,
                 _pid: str = Depends(_project_or_404)):
    """Dismiss an informational turn — an editor/writer chat leg or the editor's
    letter (NOT ask-canon, which is not a persisted turn). Atomically claims
    ``payload.state="dismissed"`` (the 409 gate + UI source of truth, Binding 10),
    then best-effort: resolves the turn's ledger row to ``dismissed``, stores the
    optional reason as ``output_feedback``, and fires one Haiku ``table.categorize``
    call to map the reason onto an existing category. 404 if the seq isn't a
    dismissable turn; 409 if already dismissed. A turn with a null ``ledger_entry_id``
    still 200s (state claimed; annotation/categorize skipped)."""
    claimed = table_service.claim_turn_dismissed(project_id, seq)
    if claimed is None:
        # Distinguish 404 (not an informational turn) from 409 (already dismissed),
        # reading the authoritative state — Binding 10.
        turn = table_service.get_turn(project_id, seq)
        if (turn is None or turn.get("speaker") not in ("editor", "writer")
                or turn.get("kind") not in ("text", "letter")):
            raise HTTPException(status_code=404,
                                detail="No dismissable turn at that seq.")
        raise HTTPException(status_code=409, detail={
            "message": "This turn is already dismissed.",
            "state": (turn.get("payload") or {}).get("state")})

    reason = (body.reason or "").strip() or None
    eid = claimed.get("ledger_entry_id")
    if eid:
        # Best-effort — the dismiss (the state claim) already succeeded; none of
        # these may fail it.
        try:
            ledger.resolve_informational(eid, "dismissed")
        except Exception:
            logger.warning("dismiss: ledger resolve failed (non-fatal) "
                           "for project %s seq %s", project_id, seq, exc_info=True)
        if reason:
            try:
                ledger_annotations_service.set_annotation(eid, output_feedback=reason)
            except Exception:
                logger.warning("dismiss: annotation failed (non-fatal) for "
                               "project %s seq %s", project_id, seq, exc_info=True)
            try:
                from app.services import table_categorize
                table_categorize.categorize_reason(project_id, reason, eid)
            except Exception:
                logger.warning("dismiss: categorize failed (non-fatal) for "
                               "project %s seq %s", project_id, seq, exc_info=True)
    return {"turn": claimed}


# --- Phase 3: proposal decisions (accept / decline / revise) -----------------


class ReviseRequest(BaseModel):
    feedback: Optional[str] = None


def _pending_proposal_or_http(project_id: str, seq: int,
                              kinds=("proposal", "append_proposal"),
                              states=("pending",)) -> dict:
    """Resolve a decideable slip at ``seq`` or raise: 404 if no such slip, 409
    (with the authoritative ``state`` in the detail — the UI settles the slip
    from it) if its state isn't in ``states``."""
    turn = table_service.get_turn(project_id, seq)
    if turn is None or turn.get("kind") not in kinds:
        raise HTTPException(status_code=404, detail="No proposal at that seq.")
    state = (turn.get("payload") or {}).get("state")
    if state not in states:
        raise HTTPException(status_code=409, detail={
            "message": f"This proposal is {state or 'not pending'} — "
                       "it can't be decided again.",
            "state": state,
        })
    return turn


def _submit_post_accept(project_id: str, source_text: str,
                        source_ref: str) -> Optional[str]:
    """Queue + coalesce the best-effort ``table.post_accept`` enrichment (review
    E): the accepted text is pushed onto the project's post-accept queue; a job
    is submitted ONLY if none is already queued/running (rapid accepts -> one
    job that drains the whole list). Tagged ``source:"table"`` so its ledger
    rows (canon.extraction / voice.propose) fold into the desk cost meter.

    Returns the enrichment job's id (fresh or the coalesced in-flight one) so
    the accept response can expose it — the UI watches it and refreshes the tail
    when the slips land. A failure here NEVER fails the accept — it's ambient
    enrichment, not the requested reply — so any exception is logged/swallowed
    and ``None`` returned."""
    try:
        table_service.queue_post_accept_item(project_id, source_text, source_ref)
        running = has_running_job(project_id, "table.post_accept")
        if running:
            return running  # coalesced: the in-flight job's drain loop picks it up

        def target(ctx):
            from app.services.table_pipeline import run_post_accept

            return run_post_accept(ctx, project_id)

        return submit_job("table.post_accept", target, project_id=project_id,
                          params={"project_id": project_id, "source": "table"})
    except Exception:
        logger.error("post_accept submit failed for project %s ref %s",
                     project_id, source_ref, exc_info=True)
        return None


def _accept_span(project_id: str, seq: int, turn: dict) -> dict:
    from app.services.review_pipeline import _reresolve_span

    payload = turn["payload"]
    manuscript = document_service.get_or_create_manuscript(project_id) or {}
    live_blocks = manuscript.get("blocks", []) or []
    # Re-anchor against the CURRENT manuscript BEFORE claiming (reuse the review
    # cascade: stored offsets hold -> matched_text moved in-block -> quote resolves
    # anywhere). Genuinely gone -> flag stale, leave pending, 409 "text has moved".
    issue_like = {
        "anchor": {"block_id": payload["block_id"], "start": payload["start"],
                   "end": payload["end"], "matched_text": payload["matched_text"]},
        "quote": payload["matched_text"],
    }
    refreshed = _reresolve_span(issue_like, live_blocks)
    if refreshed is None:
        table_service.mark_proposal_stale(project_id, seq)
        raise HTTPException(status_code=409, detail={
            "message": "The text this proposal edited has moved or changed — "
                       "re-draft it.",
            "stale": True,
        })

    applied_span = {
        "block_id": refreshed.block_id, "start": refreshed.start,
        "end": refreshed.end, "matched_text": refreshed.matched_text,
        "new_text": payload["new_text"],
    }

    def _effect(_claimed: dict) -> None:
        # The writer's acceptance IS the accepted flag (bypasses the AI write rule
        # by design). apply_span auto-snapshots before mutating and CAS-guards the
        # write; a race between re-resolve and apply surfaces as StaleFixError.
        # Raw exceptions propagate — the scaffolding's on_error rolls the claim
        # back (stale-aware) and the router below translates them to 409s.
        document_service.apply_span(
            project_id, block_id=refreshed.block_id, start=refreshed.start,
            end=refreshed.end, matched_text=refreshed.matched_text,
            new_text=payload["new_text"], job_id=turn.get("job_id"),
            actor="ai", accepted=True)

    def _on_error(pid: str, s: int, exc: BaseException) -> None:
        # StaleFixError / KeyError -> the write did not land AND the anchor moved:
        # reopen stale (Re-draft affordance). ANY other failure (review F): the
        # write did not land either (apply_span mutates atomically at its end), so
        # the claim must not stay 'applied' — reopen to pending and log.
        if isinstance(exc, (StaleFixError, KeyError)):
            table_service.reopen_proposal(pid, s, stale=True)
        else:
            table_service.reopen_proposal(pid, s)
            logger.error("span accept failed after claim for project %s seq %s",
                         pid, s, exc_info=True)

    # Atomic claim (pending -> applied) carrying the pre-computed applied_span,
    # then apply through the shared decision scaffolding; a concurrent decline
    # finds nothing to claim and 409s (AlreadyDecided).
    try:
        claimed = table_decisions.decide(
            project_id, seq, "proposal", "accept", _effect,
            ledger_entry_id=turn.get("ledger_entry_id"),
            claim_extra={"payload.applied_span": applied_span},
            on_error=_on_error)
    except table_decisions.AlreadyDecided:
        raise HTTPException(status_code=409, detail={
            "message": "This proposal was already decided."})
    except StaleFixError:
        raise HTTPException(status_code=409, detail={
            "message": "The text changed while applying this edit — re-draft it.",
            "stale": True})
    except KeyError:
        raise HTTPException(status_code=409, detail={
            "message": "The block this proposal edited no longer exists.",
            "stale": True})

    # Ambient enrichment: extract canon + (above threshold) propose voice anchors
    # from the applied text — never affects the committed accept. The job id is
    # returned so the UI can watch for the fact/anchor slips landing (review E).
    pa_job = _submit_post_accept(project_id, payload["new_text"], refreshed.block_id)
    # `claimed` IS the post-decision turn (decide returns the AFTER-image) — no
    # trailing re-fetch (review M).
    return {"turn": claimed, "post_accept_job_id": pa_job}


def _accept_append(project_id: str, seq: int, turn: dict) -> dict:
    payload = turn["payload"]
    # PRE-GENERATE the block ids (review F): a failure AFTER the $push is then
    # distinguishable from one before it by id PRESENCE — never by text (a
    # duplicate paragraph elsewhere in the manuscript can't false-positive).
    new_ids = [uuid4().hex[:12] for _ in payload["new_blocks"]]

    def _effect(_claimed: dict) -> None:
        try:
            document_service.append_ai_blocks(
                project_id, payload["new_blocks"], job_id=turn.get("job_id") or "",
                ids=new_ids)
        except Exception:
            ms = document_service.get_or_create_manuscript(project_id) or {}
            present = {b.get("id") for b in ms.get("blocks", [])}
            if not any(i in present for i in new_ids):
                # nothing landed — raise so the scaffolding rolls the claim back;
                # the router below turns this into an honest 409.
                logger.error("append accept failed for project %s seq %s",
                             project_id, seq, exc_info=True)
                raise HTTPException(status_code=409, detail={
                    "message": "Couldn't append these paragraphs — try again."})
            # the $push LANDED and a post-push step failed: the accept is real —
            # NEVER roll back (that would offer a second append of the same text).
            logger.error("append landed but a post-append step failed for project "
                         "%s seq %s (continuing as accepted)", project_id, seq,
                         exc_info=True)

    try:
        claimed = table_decisions.decide(
            project_id, seq, "append_proposal", "accept", _effect,
            ledger_entry_id=turn.get("ledger_entry_id"))
    except table_decisions.AlreadyDecided:
        raise HTTPException(status_code=409, detail={
            "message": "This proposal was already decided."})

    # Record the apply result on the now-APPLIED slip OUTSIDE the effect (D1): the
    # claim is already committed, so a failure here can NOT roll it back to pending
    # and let a re-Accept append the same blocks twice. It's a cosmetic receipt
    # decoration (the 'view in manuscript' ids), so a hiccup is best-effort — the
    # accept stands regardless.
    updated: Optional[dict] = None
    try:
        updated = table_service.record_proposal_result(
            project_id, seq, {"appended_ids": new_ids})
    except Exception:
        logger.warning("append accept: recording appended_ids failed (non-fatal) "
                       "for project %s seq %s", project_id, seq, exc_info=True)

    source_ref = f"append:{new_ids[0]}" if new_ids else "append"
    pa_job = _submit_post_accept(project_id, "\n\n".join(payload["new_blocks"]),
                                 source_ref)
    # record_proposal_result returns the AFTER-image; `claimed` (also AFTER, from
    # the decision) is the fallback — no trailing re-fetch (review M).
    return {"turn": updated or claimed, "post_accept_job_id": pa_job}


@router.post("/turns/{seq}/proposal/accept")
def accept_proposal(project_id: str, seq: int,
                    _pid: str = Depends(_project_or_404)):
    """Accept a pending slip: claim it atomically, then apply through the real
    attribution machinery — ``apply_span(actor='ai', accepted=True)`` for a span
    diff (auto-snapshot + CAS + ``ai_edit`` provenance) or ``append_ai_blocks`` for
    a continuation. Records the outcome on the generation's ledger row. 409 if
    already decided or the anchor has moved (the slip stays pending + stale)."""
    turn = _pending_proposal_or_http(project_id, seq)
    if turn["kind"] == "append_proposal":
        return _accept_append(project_id, seq, turn)
    return _accept_span(project_id, seq, turn)


@router.post("/turns/{seq}/proposal/decline")
def decline_proposal(project_id: str, seq: int,
                     _pid: str = Depends(_project_or_404)):
    """Decline a pending slip: claim it atomically (mutually exclusive with
    accept), record the ledger outcome as dismissed, and NEVER touch the
    manuscript. 409 if already decided."""
    turn = _pending_proposal_or_http(project_id, seq)
    try:
        claimed = table_decisions.decide(
            project_id, seq, turn["kind"], "decline",
            effect_fn=lambda _claimed: None,          # decline touches nothing
            ledger_entry_id=turn.get("ledger_entry_id"))
    except table_decisions.AlreadyDecided:
        raise HTTPException(status_code=409, detail={
            "message": "This proposal was already decided."})
    return {"turn": claimed}  # the AFTER-image — no trailing re-fetch (review M)


def _turn_context_doc(turn: Optional[dict]) -> Optional[str]:
    """The galley doc a turn was sent in (``payload.context_doc``; None if absent
    / a pre-GW3.5 turn). A revise / take / steer follow-up inherits its ROOT
    author turn's mode via this, so a concept-mode proposal's revision reasons
    over the SAME full concept it was first drafted with — not the manuscript
    default (GW3.5 doc-aware context). None → run_table_turn defaults manuscript."""
    return ((turn or {}).get("payload") or {}).get("context_doc")


@router.post("/turns/{seq}/proposal/revise")
def revise_proposal(project_id: str, seq: int, body: ReviseRequest,
                    _pid: str = Depends(_project_or_404)):
    """Revise a slip (span OR continue-from-here): submit a fresh generation job
    (the writer's feedback + the old draft) WITHOUT touching the manuscript. The
    job generates FIRST, then atomically supersedes the old slip and posts a new
    pending one (table_proposals). PENDING and DECLINED slips are revisable (a
    reopened declined receipt's "Ask again" is this endpoint — P3 review C2);
    applied/superseded 409 with the authoritative state. 409 too while a table
    turn is already in flight."""
    turn = _pending_proposal_or_http(project_id, seq,
                                     states=("pending", "declined"))
    _guard_one_in_flight(project_id)
    feedback = (body.feedback or "").strip() or "Please revise this edit."
    # Inherit the mode the proposal was originally drafted in (its root author
    # turn), so a concept-mode proposal's revision keeps the full concept.
    root_turn = table_service.get_turn(project_id, (turn.get("payload") or {}).get("reply_to"))
    author = table_service.append_author_turn(
        project_id, feedback, addressed="writer",
        request={"mode": "revise", "target_seq": seq, "feedback": feedback},
        context_doc=_turn_context_doc(root_turn))
    try:
        job_id = _submit_table_turn(project_id, author["seq"], "writer")
    except JobInFlightError as busy:
        raise HTTPException(status_code=409, detail={
            "message": "A table turn is already in progress for this project — "
                       "re-attach to it instead of starting another.",
            "job_id": busy.job_id})
    except Exception as exc:
        logger.error("table revise submit failed for project %s seq %s",
                     project_id, seq, exc_info=True)
        raise HTTPException(status_code=503, detail=to_user_message(exc))
    return {"turn": author, "job_id": job_id}


# --- Phase 4: riff pitch decisions (take / decline) + steer ------------------


class SteerRequest(BaseModel):
    text: str = Field(max_length=2000)


def _pending_pitch_or_http(project_id: str, seq: int) -> dict:
    """Resolve a PENDING pitch at ``seq`` or raise: 404 if no such pitch, 409
    (with the authoritative state) if already decided."""
    pitch = table_service.get_turn(project_id, seq)
    if pitch is None or pitch.get("kind") != "riff_pitch":
        raise HTTPException(status_code=404, detail="No pitch at that seq.")
    state = (pitch.get("payload") or {}).get("state")
    if state != "pending":
        raise HTTPException(status_code=409, detail={
            "message": f"This pitch is {state or 'not pending'} — "
                       "it can't be decided again.",
            "state": state,
        })
    return pitch


def _pitch_state(project_id: str, seq: int) -> Optional[str]:
    """The authoritative current state of a pitch (for a race-loser's 409 detail,
    J3) — a concurrent decision may have moved it since we read it pending."""
    pitch = table_service.get_turn(project_id, seq)
    return (pitch.get("payload") or {}).get("state") if pitch else None


@router.post("/turns/{seq}/pitch/take")
def take_pitch(project_id: str, seq: int, _pid: str = Depends(_project_or_404)):
    """Take a pitch: convert it into a normal Phase-3 proposal request. ORDER
    (D2): the one-in-flight guard runs BEFORE the claim (a busy desk 409s with the
    pitch untouched — no transient ``taken`` for a racing sibling to read), THEN
    claim ``pending→taken`` atomically, THEN persist the ``Take: "<label>"`` author
    turn carrying a span (if the riff root brought a MANUSCRIPT quote) or an append
    proposal request with the pitch folded into the instruction, THEN submit the
    table.turn job → the Writer drafts a normal declineable/revisable proposal.
    Returns ``{job_id, turn_seq}`` — ``turn_seq`` is the Take turn (the stalled-
    retry target when ``job_id`` is None). Sticky shared-row outcome (Binding 4)
    is applied after. 409 if already decided or a turn is in flight."""
    from app.services.table_proposals import _first_manuscript_quote

    pitch = _pending_pitch_or_http(project_id, seq)
    payload = pitch["payload"]
    root_seq, segment = int(payload["reply_to"]), int(payload["segment"])
    label, pitch_text = payload.get("label") or "this pitch", payload.get("text") or ""
    # Guard BEFORE the claim (D2): a busy desk 409s with the pitch UNTOUCHED. The
    # claim-first order was meant to avoid orphaned author turns, but the author
    # turn is persisted only after the guard either way — so claim-first bought
    # nothing and exposed a transient `taken` a racing sibling decline could read
    # (settle then stamped a spurious 'accepted'). The atomic backstop on submit
    # (exclusive) closes the residual guard→submit TOCTOU.
    _guard_one_in_flight(project_id)
    captured: dict = {"job_id": None, "turn_seq": None}

    def _effect(_claimed: dict) -> None:
        root_turn = table_service.get_turn(project_id, root_seq) or {}
        quote = _first_manuscript_quote(root_turn)
        instruction = f'Take the pitch "{label}": {pitch_text}'
        if quote is not None:
            request = {"mode": "proposal", "instruction": instruction, "pitch_ref": seq}
            quotes = [quote]
        else:
            request = {"mode": "append", "instruction": instruction, "pitch_ref": seq}
            quotes = None
        author = table_service.append_author_turn(
            project_id, f'Take: "{label}"', quotes=quotes, addressed="writer",
            request=request, context_doc=_turn_context_doc(root_turn))
        captured["turn_seq"] = author["seq"]  # B2: the retry target for the slip
        # Submit honesty (mirrors /turns): a submit failure — INCLUDING the atomic
        # one-in-flight backstop losing a TOCTOU race (JobInFlightError, a plain
        # Exception subclass) — leaves the Take turn persisted and returns
        # job_id=None, never rolling the taken pitch back. The slip arms its
        # stalled-retry banner from turn_seq and re-submits via /reply.
        try:
            captured["job_id"] = _submit_table_turn(project_id, author["seq"], "writer")
        except Exception:
            logger.error("pitch take job submit failed for project %s pitch %s",
                         project_id, seq, exc_info=True)
            captured["job_id"] = None

    try:
        table_decisions.decide(project_id, seq, "riff_pitch", "take", _effect,
                               record_outcome=False)
    except table_decisions.AlreadyDecided:
        raise HTTPException(status_code=409, detail={
            "message": "This pitch was already decided.",
            "state": _pitch_state(project_id, seq)})  # J3
    # Sticky shared-row outcome: any take makes the row 'accepted' (never undone).
    table_service.settle_pitch_ledger_outcome(project_id, root_seq, segment)
    return {"job_id": captured["job_id"], "turn_seq": captured["turn_seq"]}


@router.post("/turns/{seq}/pitch/decline")
def decline_pitch(project_id: str, seq: int, _pid: str = Depends(_project_or_404)):
    """Decline a pitch: claim ``pending→declined`` atomically (mutually exclusive
    with take). The shared row becomes ``dismissed`` ONLY when this was the
    segment's last undecided pitch and none was taken (Binding 4). 409 if already
    decided."""
    pitch = _pending_pitch_or_http(project_id, seq)
    root_seq = int(pitch["payload"]["reply_to"])
    segment = int(pitch["payload"]["segment"])
    try:
        claimed = table_decisions.decide(
            project_id, seq, "riff_pitch", "decline",
            effect_fn=lambda _c: None, record_outcome=False)
    except table_decisions.AlreadyDecided:
        raise HTTPException(status_code=409, detail={
            "message": "This pitch was already decided.",
            "state": _pitch_state(project_id, seq)})  # J3
    table_service.settle_pitch_ledger_outcome(project_id, root_seq, segment)
    return {"turn": claimed}


@router.post("/turns/{seq}/riff/steer")
def steer_riff(project_id: str, seq: int, body: SteerRequest,
               _pid: str = Depends(_project_or_404)):
    """Steer a riff: start a continuation SEGMENT (n+1, its own full budget). 404
    unless ``seq`` is a riff root (an author turn whose ``request.mode == 'riff'``).

    Group C: a steer only ever runs when the desk is IDLE — while a turn is in
    flight this 409s (the old ``{queued:true}`` was an unkeepable promise: a steer
    persisted mid-job was matched to ANY table job, including Take proposal jobs
    that never read history and riffs past their last history read, and was
    silently lost). ORDER (C1/C2): guard → persist the steer turn (addressed to
    the writer so a failed continuation's Retry via /reply works — B1) with the
    continuation request attached in ONE insert → submit → and ONLY after a
    successful submit supersede this root's still-pending pitches + settle. A
    submit failure (503) or a lost one-active race (409) therefore leaves the
    pitches decidable and the steer turn inert (retryable), never a half-torn-down
    segment."""
    root = table_service.get_turn(project_id, seq)
    req = ((root or {}).get("payload") or {}).get("request") or {}
    if root is None or root.get("speaker") != "author" or req.get("mode") != "riff":
        raise HTTPException(status_code=404, detail="No riff to steer at that seq.")
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="a steer needs a line")

    # C1/C3: a steer can only start an idle continuation. While ANY table turn (or
    # a table-sourced letter) is in flight, 409 with the running job id — nothing
    # is persisted, so a busy desk never accrues a stranded steer turn.
    _guard_one_in_flight(project_id)

    segment = table_service.last_riff_segment(project_id, seq)
    steer = table_service.append_author_turn(
        project_id, text, addressed="writer",
        request={"mode": "riff", "segment": segment + 1, "reply_to": seq},
        payload_extra={"riff_steer": {"root": seq}},
        context_doc=_turn_context_doc(root))
    try:
        job_id = _submit_table_turn(project_id, steer["seq"], "writer")
    except JobInFlightError as busy:
        # Lost the atomic one-active race in the guard→submit window (C5): the
        # steer turn stays (retryable via /reply); pitches remain decidable.
        raise HTTPException(status_code=409, detail={
            "message": "A table turn is already in progress for this project — "
                       "re-attach to it instead of starting another.",
            "job_id": busy.job_id})
    except Exception as exc:
        logger.error("riff steer continuation submit failed for project %s root %s",
                     project_id, seq, exc_info=True)
        raise HTTPException(status_code=503, detail=to_user_message(exc))

    # Success — NOW tear down the old segment (C2): supersede this root's still-
    # pending pitches (a supersede never downgrades an already-'accepted' row —
    # settle re-derives it) and settle the shared ledger row.
    table_service.supersede_pending_pitches(project_id, seq, segment)
    table_service.settle_pitch_ledger_outcome(project_id, seq, segment)
    return {"job_id": job_id}


# --- Phase 3: canon-fact + voice-anchor slips through their gates ------------


class RejectRequest(BaseModel):
    reason: Optional[str] = None


def _decide_gate(project_id: str, kind: str, key: str, entity_id: str,
                 decide, get_entity, decided_state: str) -> dict:
    """THE gate-decision helper (review H + M): scope, decide, mirror, translate.

    1. **Project scoping** (the canon router's ``_fact_in_project_or_404`` rule):
       an entity belonging to another project 404s — never decidable through a
       different project's URL.
    2. Run the queue decision. A ``ValueError`` (e.g. canon's reject-guard on a
       supersede dead-end) is a 409 with the service's reason.
    3. Refused (already decided elsewhere): re-read, 404 if gone, else mirror
       the ACTUAL status onto the slip (``set_gate_turn_state``, only for slip-
       representable states) and 409 with ``{message, status}`` — the UI settles
       the slip from it, so no eternally-live Approve/Reject buttons.
    4. Success: mirror ``decided_state`` onto the slip and return the entity.
    """
    entity = get_entity(entity_id)
    if entity is None or entity.get("project_id") != project_id:
        raise HTTPException(status_code=404, detail=f"No such {kind}.")
    try:
        result = decide(entity_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if result is None:
        fresh = get_entity(entity_id)
        if fresh is None or fresh.get("project_id") != project_id:
            raise HTTPException(status_code=404, detail=f"No such {kind}.")
        actual = fresh.get("status")
        if actual in ("approved", "rejected"):
            table_service.set_gate_turn_state(project_id, kind, key, entity_id,
                                              actual)
        raise HTTPException(status_code=409, detail={
            "message": f"This {kind} is {actual} — it can't be decided again.",
            "status": actual})
    table_service.set_gate_turn_state(project_id, kind, key, entity_id,
                                      decided_state)
    return result


@router.post("/facts/{fact_id}/approve")
def approve_fact_at_table(project_id: str, fact_id: str,
                          _pid: str = Depends(_project_or_404)):
    """Approve a proposed canon fact from its slip (Canon Book reflects it)."""
    return {"fact": _decide_gate(
        project_id, "fact", "fact_id", fact_id,
        canon_service.approve_fact, canon_service.get_fact, "approved")}


@router.post("/facts/{fact_id}/reject")
def reject_fact_at_table(project_id: str, fact_id: str, body: RejectRequest,
                         _pid: str = Depends(_project_or_404)):
    """Reject a proposed canon fact from its slip (records the outcome)."""
    return {"fact": _decide_gate(
        project_id, "fact", "fact_id", fact_id,
        lambda fid: canon_service.reject_fact(fid, reason=body.reason),
        canon_service.get_fact, "rejected")}


@router.post("/anchors/{anchor_id}/approve")
def approve_anchor_at_table(project_id: str, anchor_id: str,
                            _pid: str = Depends(_project_or_404)):
    """Approve a proposed voice anchor from its slip (Studio reflects it)."""
    return {"anchor": _decide_gate(
        project_id, "anchor", "anchor_id", anchor_id,
        lambda aid: voice_anchor_service.approve_anchor(aid, project_id=project_id),
        lambda aid: voice_anchor_service.get_anchor(aid, project_id=project_id),
        "approved")}


@router.post("/anchors/{anchor_id}/reject")
def reject_anchor_at_table(project_id: str, anchor_id: str, body: RejectRequest,
                           _pid: str = Depends(_project_or_404)):
    """Reject a proposed voice anchor from its slip (records the outcome)."""
    return {"anchor": _decide_gate(
        project_id, "anchor", "anchor_id", anchor_id,
        lambda aid: voice_anchor_service.reject_anchor(aid, reason=body.reason,
                                                       project_id=project_id),
        lambda aid: voice_anchor_service.get_anchor(aid, project_id=project_id),
        "rejected")}


# --- Phase 3: ask for a read — the editorial letter from the table -----------


class LetterRequest(BaseModel):
    """Optional body for POST /letter (GW3.2 c1). ``basis`` picks what the read
    is over: ``"manuscript"`` (default, today's behavior) or ``"concept"`` (a
    LETTER-ONLY read of the concept doc). No body at all == manuscript."""

    basis: Literal["manuscript", "concept"] = "manuscript"


@router.post("/letter")
def request_letter(project_id: str, body: Optional[LetterRequest] = None,
                   _pid: str = Depends(_project_or_404)):
    """Ask for a read FROM the table: run the existing review pipeline and deliver
    a ``letter`` turn referencing the persisted review. 409 if a review OR a table
    turn is already running (don't double-bill a whole-manuscript letter pass).

    A ``concept`` basis (GW3.2 c1) forces a letter-only depth and pins no
    manuscript version; the default ``manuscript`` basis is unchanged.

    The job carries ``params={"source": "table"}`` so its ledger rows fold into
    the desk cost meter (it IS a review workflow, not ``table.%``). Returns
    ``{"job_id", "review_id"}``."""
    if review_service.has_running_review(project_id):
        raise HTTPException(status_code=409,
                            detail="A review is already running for this project.")
    running = has_running_table_job(project_id)
    if running:
        raise HTTPException(status_code=409, detail={
            "message": "A table turn is already in progress — wait for it to "
                       "finish before asking for a read.",
            "job_id": running})

    basis = body.basis if body else "manuscript"
    # F4 (GW3.2 review): TOCTOU guard. The offer card can sit open while the writer
    # clears the concept — so re-check the concept has non-blank text HERE, before
    # any review row or job is created, rather than billing an opus letter over an
    # empty doc. A manuscript read is unaffected (its own empty-check is client-side
    # in askForRead).
    if basis == "concept":
        concept = concept_service.get_or_create_concept(project_id)
        if not any((b.get("text") or "").strip() for b in concept.get("blocks", [])):
            raise HTTPException(
                status_code=409,
                detail="The concept is empty — write a little concept first, "
                       "then ask for a read.")
    # A concept read is letter-only; a manuscript read keeps the per-note jumps
    # (DM4) via letter+comments.
    depth = "letter" if basis == "concept" else "letter+comments"
    review = review_service.create_review(
        project_id, version_number=None if basis == "concept" else 0,
        depth=depth, job_id="pending", basis=basis)
    review_id = review["_id"]
    # TOCTOU closure (mirrors reviews.request_review): insert-then-count arbiter.
    if review_service.count_running_reviews(project_id) > 1:
        review_service.set_status(review_id, "failed",
                                  error="duplicate simultaneous letter request")
        raise HTTPException(status_code=409,
                            detail="A review is already running for this project.")

    def target(ctx):
        from app.services.table_pipeline import run_table_letter

        return run_table_letter(ctx, project_id, review_id, depth, basis)

    try:
        job_id = submit_job("review", target, project_id=project_id,
                            params={"source": "table", "review_id": review_id})
    except Exception as exc:
        review_service.set_status(review_id, "failed",
                                  error=to_user_message(exc)[:500])
        raise HTTPException(status_code=503, detail=to_user_message(exc))
    review_service.set_job_id(review_id, job_id)
    return {"job_id": job_id, "review_id": review_id}


@router.get("/cost")
def get_cost(project_id: str, _pid: str = Depends(_project_or_404)):
    """Running desk spend for this project: ``{"total_usd", "ai_calls"}`` over
    the project's ``table.%`` ledger rows (unpriced rows count as $0; ``ai_calls``
    counts provider calls, not turns)."""
    return ledger.project_table_cost(project_id)


@router.get("/turns")
def list_turns(project_id: str, after_seq: int = 0, limit: int = 200,
               _pid: str = Depends(_project_or_404)):
    # Clamp to a sane window for the client paging loop: floor 1, ceiling 500.
    limit = max(1, min(limit, 500))
    return table_service.list_turns(project_id, after_seq=after_seq, limit=limit)


@router.delete("/turns")
def clear_turns(project_id: str, _pid: str = Depends(_project_or_404)):
    """Clear the whole table conversation (GW3.6 slice 3, hard delete). 409 while
    a turn/letter job is in flight (don't clear mid-stream). Idempotent — clearing
    an already-empty thread is a clean ``{"deleted": 0}``. The manuscript, canon,
    concept, and the trace ledger are untouched (this only removes table turns +
    riff envelopes)."""
    _guard_one_in_flight(project_id)
    deleted = table_service.clear_turns(project_id)
    return {"deleted": deleted}
