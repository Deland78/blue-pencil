"""Canon API (Story Bible 2.0, Phase 3, canon-system plan §4 C7 + §8).

The HTTP surface under ``/projects/{project_id}/canon`` — browse approved canon
grouped by entity (the Canon rail), the review queue, the three queue decisions
(approve / reject / edit), ask-the-canon with validated citations, and the
writer-held fact controls (create / edit / retire under ``/canon/facts``,
GW 3.4).

This router owns only HTTP translation; all canon business logic lives in
``canon_service``. One invariant from §8 shapes it:

* **Refusals are re-read, never 500s.** Service decisions are conditional
  transitions that return ``None`` when they do not apply. The router re-reads
  the fact to tell the cases apart: a missing fact is ``404``; a fact already
  decided (double-approve, lost supersede race, already-retired) is ``409`` with
  a reason that names the actual state. The rejected-supersede-target dead-end is
  surfaced, not hidden — both as a ``409`` on approve and as a ``blocked_reason``
  on the queue item so the UI can explain it and offer reject.

The FDD asymmetry — writer-authored prose is never auto-edited — was embodied by
the report-only ``POST /check`` gate, retired in GW 3.4 (unwired; zero callers).
The principle lives forward in PR 2's crosscheck, which runs the gate
``repair=False`` and reports conflicts as a table slip, never touching the prose.

All handlers are sync ``def`` (sync PyMongo throughout) and authorize the
project exactly like ``routers/reviews.py`` via :func:`_project_or_404`. Service
reads already project out Mongo's raw ``_id``, so nothing here re-introduces a
raw ``find()`` or leaks an ObjectId.
"""
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.database import db
from app.models.canon import EntityType, FactStatus, Importance, SourceKind
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import canon_service
from app.services.error_handling import handle_endpoint_errors
from app.services.job_service import JobInFlightError, submit_job
from app.services.project_helpers import get_project_or_404
from app.services.user_errors import to_user_message

logger = logging.getLogger(__name__)


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])


# --- request models ----------------------------------------------------------


class RejectRequest(BaseModel):
    reason: Optional[str] = None


class EditRequest(BaseModel):
    text: str
    entity_name: Optional[str] = None
    importance: Optional[str] = None


class AskRequest(BaseModel):
    question: str
    scene_ceiling: Optional[int] = None


class CreateFactRequest(BaseModel):
    text: str
    entity_type: str
    entity_name: Optional[str] = None
    importance: Optional[str] = None
    effective_from: Optional[int] = None


class UpdateFactRequest(BaseModel):
    text: str
    entity_name: Optional[str] = None
    importance: Optional[str] = None
    effective_from: Optional[int] = None


# --- helpers -----------------------------------------------------------------


def _project_or_404(project_id: str, current_user: User = Depends(get_current_user)) -> str:
    """Resolve + authorize the project; 404 if it doesn't exist for this user."""
    get_project_or_404(project_id, current_user.id)
    return project_id


def _fact_in_project_or_404(project_id: str, fact_id: str) -> dict:
    """Load a fact and confirm it belongs to ``project_id``; 404 otherwise.

    ``_project_or_404`` authorizes the URL's project, but the per-fact decisions
    key on the GLOBAL fact id — without this a fact from another project could be
    approved / rejected / edited via a different project's URL (a latent
    cross-tenant hole out of LOCAL_MODE, where one user owns many projects).
    ``project_id`` is immutable, so a check before the service call is race-safe."""
    fact = canon_service.get_fact(fact_id)
    if fact is None or fact.get("project_id") != project_id:
        raise HTTPException(status_code=404, detail="Fact not found")
    return fact


_HINT_SNIPPET_CHARS = 160


def _resolve_dedupe_hint(hint_id: Optional[str]) -> Optional[dict]:
    """Resolve a proposed fact's ``dedupe_hint`` id into the hinted fact's
    identity (§8: the queue UI must show the hinted fact's entity NAME, since a
    same-``entity_type`` fallback can point at a DIFFERENT entity). ``None`` when
    there is no hint or the hinted fact has since vanished."""
    if not hint_id:
        return None
    hinted = canon_service.get_fact(hint_id)
    if hinted is None:
        return None
    text = hinted.get("text", "") or ""
    snippet = text if len(text) <= _HINT_SNIPPET_CHARS else text[:_HINT_SNIPPET_CHARS] + "…"
    return {
        "fact_id": hinted["id"],
        "entity_name": hinted.get("entity_name"),
        "entity_type": hinted.get("entity_type"),
        "text": snippet,
    }


def _supersede_blocked_reason(fact: dict) -> Optional[str]:
    """If this proposed fact supersedes a target that is no longer approvable,
    return a human reason (the dead-end from §8); else ``None``. An edit whose
    supersede target was rejected/retired/deleted can never be approved — the
    writer must reject it and re-propose against the current fact."""
    old_id = fact.get("supersedes")
    if not old_id:
        return None
    old = canon_service.get_fact(old_id)
    if old is None:
        return ("The fact this edit would replace no longer exists, so it can't "
                "be approved. Reject it and re-propose against the current fact.")
    if old.get("superseded_by") == fact["id"]:
        # The Task-2 crash-retry interim state: the retire leg already landed
        # for THIS fact (old retired with superseded_by pointing here) but the
        # approve leg didn't. approve_fact explicitly heals this on retry — not
        # a dead-end, and advising "reject and re-propose" here would
        # permanently orphan the retired fact out of canon.
        return None
    if old.get("status") != FactStatus.APPROVED.value:
        return (f"The fact this edit would replace is no longer approved "
                f"(it is {old['status']}), so this edit can't be approved. "
                f"Reject it and re-propose against the current fact.")
    return None


def _parse_importance(raw: Optional[str]) -> Optional[Importance]:
    """Parse an importance enum string; 422 on a bad value (shared by the
    queue-edit and writer-fact handlers). ``None`` passes through unchanged —
    the caller decides its default (create -> NORMAL; edit -> keep current)."""
    if raw is None:
        return None
    try:
        return Importance(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"invalid importance: {raw}")


# --- browse ------------------------------------------------------------------


@router.get("")
def browse_canon(project_id: str, _pid: str = Depends(_project_or_404)):
    """Approved canon grouped by entity (prose only), with an approved-fact
    count for the rail header."""
    groups = canon_service.list_facts_grouped_by_entity(project_id)
    approved_count = sum(len(g["facts"]) for g in groups)
    return {"groups": groups, "approved_count": approved_count}


@router.get("/queue")
def get_queue(project_id: str, _pid: str = Depends(_project_or_404)):
    """The review queue: proposed facts, each enriched with the resolved
    dedupe-hint identity and any supersede dead-end reason."""
    items = []
    for fact in canon_service.list_proposed(project_id):
        item = dict(fact)
        item["dedupe_hint_fact"] = _resolve_dedupe_hint(fact.get("dedupe_hint"))
        item["blocked_reason"] = _supersede_blocked_reason(fact)
        items.append(item)
    return {"items": items}


# --- queue decisions ---------------------------------------------------------


@router.post("/queue/{fact_id}/approve")
def approve(project_id: str, fact_id: str, _pid: str = Depends(_project_or_404)):
    _fact_in_project_or_404(project_id, fact_id)
    result = canon_service.approve_fact(fact_id)
    if result is not None:
        return result

    # Refused. Re-read to disambiguate 404 (missing) from 409 (already decided /
    # supersede dead-end) — never a 500.
    fresh = canon_service.get_fact(fact_id)
    if fresh is None:
        raise HTTPException(status_code=404, detail="Fact not found")

    status = fresh["status"]
    if status == FactStatus.PROPOSED.value:
        # Still proposed after a refusal -> the supersede target is no longer
        # approvable (the dead-end). Name it so the UI can offer reject.
        reason = _supersede_blocked_reason(fresh)
        raise HTTPException(
            status_code=409,
            detail=reason or ("This fact could not be approved due to a "
                              "concurrent change — reload the queue and retry."),
        )
    raise HTTPException(
        status_code=409,
        detail=f"This fact is already {status}; it can't be approved again.",
    )


@router.post("/queue/{fact_id}/reject")
def reject(project_id: str, fact_id: str, body: RejectRequest,
           _pid: str = Depends(_project_or_404)):
    _fact_in_project_or_404(project_id, fact_id)
    try:
        result = canon_service.reject_fact(fact_id, reason=body.reason)
    except ValueError as exc:
        # Reject-guard: this proposal is the pending replacement of a retired
        # fact — rejecting it would orphan the retired fact. 409 with the
        # service's reason (the escape is approving it).
        raise HTTPException(status_code=409, detail=str(exc))
    if result is not None:
        return result

    fresh = canon_service.get_fact(fact_id)
    if fresh is None:
        raise HTTPException(status_code=404, detail="Fact not found")
    raise HTTPException(
        status_code=409,
        detail=f"This fact is already {fresh['status']}; it can't be rejected.",
    )


@router.post("/queue/{fact_id}/edit")
def edit(project_id: str, fact_id: str, body: EditRequest,
         _pid: str = Depends(_project_or_404)):
    _fact_in_project_or_404(project_id, fact_id)
    importance = _parse_importance(body.importance)
    try:
        return canon_service.edit_fact(
            fact_id, body.text, entity_name=body.entity_name, importance=importance,
        )
    except canon_service.FactTextError as exc:
        # blank / JSON-blob text — bad input, never a state conflict.
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        msg = str(exc)
        # edit_fact raises for a missing fact (404) OR a closed-history target
        # (rejected/retired -> 409, immutable audit history).
        if "not found" in msg:
            raise HTTPException(status_code=404, detail=msg)
        raise HTTPException(status_code=409, detail=msg)


# --- writer-held fact controls (GW 3.4 §4.3) ---------------------------------
#
# Synchronous, no AI: a manual create bypasses extraction by design, and edit /
# retire compose the existing service transitions. Every error body is a
# hand-authored domain message (the same standard as the queue decisions) — no
# provider string ever passes through here, so no ``to_user_message`` wrapping.


@router.post("/facts", status_code=201)
def create_fact(project_id: str, body: CreateFactRequest,
                _pid: str = Depends(_project_or_404)):
    """Add a writer-typed fact to canon, born-APPROVED (D1). Returns the stored
    fact plus a resolved, NON-BLOCKING ``dedupe_hint_fact`` (entity name +
    snippet) when a similar approved fact already exists — the writer decides;
    the hint never blocks the insert. 422 on blank/JSON-blob text or a bad
    ``entity_type``/``importance``."""
    try:
        entity_type = EntityType(body.entity_type)
    except ValueError:
        raise HTTPException(status_code=422,
                            detail=f"invalid entity_type: {body.entity_type}")
    importance = _parse_importance(body.importance)
    try:
        fact = canon_service.create_manual_fact(
            project_id, entity_type, body.text,
            entity_name=body.entity_name,
            importance=importance if importance is not None else Importance.NORMAL,
            effective_from=body.effective_from,
        )
    except ValueError as exc:
        # empty / JSON-blob text — the validator's plain ValueError.
        raise HTTPException(status_code=422, detail=str(exc))
    result = dict(fact)
    result["dedupe_hint_fact"] = _resolve_dedupe_hint(fact.get("dedupe_hint"))
    return result


@router.put("/facts/{fact_id}")
def update_fact(project_id: str, fact_id: str, body: UpdateFactRequest,
                _pid: str = Depends(_project_or_404)):
    """Edit an APPROVED fact in one writer step (D2: supersede + auto-approve).
    404 for an unknown / cross-project fact; 409 for a closed-history or
    still-PROPOSED target (naming the actual status). On a lost supersede race
    the successor is left standing in the queue and this returns 409 carrying
    ``queued_fact_id`` — an honest pointer the UI can link, never an auto-watch."""
    _fact_in_project_or_404(project_id, fact_id)
    importance = _parse_importance(body.importance)
    try:
        result = canon_service.edit_approved_fact(
            fact_id, body.text, entity_name=body.entity_name,
            importance=importance, effective_from=body.effective_from,
        )
    except canon_service.FactTextError as exc:
        # blank / JSON-blob text — bad input (422), same matrix cell as POST.
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        msg = str(exc)
        # missing fact -> 404; non-APPROVED target (closed history / proposed)
        # -> 409 with the service's status-naming message.
        if "not found" in msg:
            raise HTTPException(status_code=404, detail=msg)
        raise HTTPException(status_code=409, detail=msg)

    if result["status"] == FactStatus.APPROVED.value:
        out = dict(result)
        out["dedupe_hint_fact"] = _resolve_dedupe_hint(result.get("dedupe_hint"))
        return out
    if result["status"] == FactStatus.PROPOSED.value:
        # A concurrent edit won the supersede race. The proposal is LEFT
        # STANDING (never auto-rejected, Task 2 contract); point the writer at
        # the queue and carry the id so the UI can link it.
        return JSONResponse(status_code=409, content={
            "detail": ("A concurrent change beat this edit — your new text is "
                       "waiting in the review queue."),
            "queued_fact_id": result["id"],
        })
    # The successor itself was decided concurrently (e.g. a queue reject won
    # the race). It is NOT in the queue — say what actually happened; the
    # original fact is unchanged.
    return JSONResponse(status_code=409, content={
        "detail": (f"A concurrent change beat this edit — the draft was "
                   f"{result['status']} before it could land; the original "
                   "fact is unchanged."),
    })


@router.post("/facts/{fact_id}/retire")
def retire_fact_endpoint(project_id: str, fact_id: str,
                         _pid: str = Depends(_project_or_404)):
    """Retire an APPROVED fact (D3). 404 for an unknown / cross-project fact;
    409 when the fact is not approvable-to-retired (already retired, or never
    approved) with a message that names the actual status."""
    _fact_in_project_or_404(project_id, fact_id)
    result = canon_service.retire_fact(fact_id)
    if result is not None:
        return result

    fresh = canon_service.get_fact(fact_id)
    if fresh is None:
        raise HTTPException(status_code=404, detail="Fact not found")
    status = fresh["status"]
    if status == FactStatus.RETIRED.value:
        raise HTTPException(status_code=409, detail="This fact is already retired.")
    if status == FactStatus.APPROVED.value:
        # An approve landed between the refused conditional write and this
        # re-read — a retry will retire it (mirrors approve's refusal path).
        raise HTTPException(
            status_code=409,
            detail="This fact changed due to a concurrent edit — retry.",
        )
    raise HTTPException(
        status_code=409,
        detail=f"This fact is not approved (it is {status}), so it can't be retired.",
    )


# --- crosscheck (GW 3.4 PR 2, §4.3) ------------------------------------------
#
# Fire a background ``canon.crosscheck`` job that runs the continuity gate scoped
# to this ONE approved fact against the whole story (repair OFF) and lands the
# result as a read-only ``continuity`` slip at the desk. Exclusive per project:
# one crosscheck at a time (a same-project race 409s with the winner's id — a
# plain notice, NOT an auto re-attach target; Fable pin §4.3).


@router.post("/facts/{fact_id}/crosscheck")
def crosscheck_fact(project_id: str, fact_id: str,
                    _pid: str = Depends(_project_or_404)):
    """Queue a background crosscheck of one canon fact against the whole story.
    Returns ``{job_id}``. 404 for an unknown / cross-project fact; 409
    ``{message, job_id}`` when a crosscheck is already in flight for this project.
    No request body — the gate re-reads the fact and assembles the basis itself
    (a fact retired between fire and run lands an honest ``skipped_gone`` slip)."""
    _fact_in_project_or_404(project_id, fact_id)

    def target(ctx):
        from app.services.table_pipeline import run_canon_crosscheck
        return run_canon_crosscheck(ctx, project_id, fact_id)

    try:
        job_id = submit_job(
            "canon.crosscheck", target, project_id=project_id,
            params={"project_id": project_id, "fact_id": fact_id},
            exclusive=True)
    except JobInFlightError as exc:
        raise HTTPException(status_code=409, detail={
            "message": ("A crosscheck is already running — try again when it "
                        "finishes."),
            "job_id": exc.job_id,
        })
    return {"job_id": job_id}


# --- ask-the-canon -----------------------------------------------------------


@router.post("/ask")
@handle_endpoint_errors("ask_canon")
def ask(project_id: str, body: AskRequest, _pid: str = Depends(_project_or_404)):
    """Answer a question strictly from approved canon (Haiku, billed). A blank
    question 422s BEFORE any provider call — never bill an unanswerable blank."""
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=422, detail="question must be non-empty")
    try:
        answer = canon_service.ask_canon(
            project_id, question, scene_ceiling=body.scene_ceiling,
        )
    except (RuntimeError, ValueError) as exc:
        # Honest upstream failure — not a 500 masquerade or a fake empty answer.
        # The raw exception (which embeds the provider/SDK string) goes to logs;
        # the writer sees only a sanitized human sentence (P1 kill-list).
        logger.error("ask-canon failed for project %s", project_id, exc_info=True)
        raise HTTPException(status_code=502, detail=to_user_message(exc))
    return answer.model_dump()


# --- canon-extract-from-text (GW3 P6 A4) -------------------------------------


def _source_kind(source: str) -> SourceKind:
    """concept → CONCEPT, anything else (manuscript) → DRAFT (GW3 P6 A4)."""
    return SourceKind.CONCEPT if source == "concept" else SourceKind.DRAFT


class ExtractRequest(BaseModel):
    text: str
    source: Literal["concept", "manuscript"]
    source_ref: str = ""


@router.post("/extract")
def extract_from_text(project_id: str, body: ExtractRequest,
                      _pid: str = Depends(_project_or_404)):
    """Queue a background canon-extraction job over writer-selected text (#1
    pull-facts) or a concept section (#2 commit-section). Returns ``{job_id}``. A
    blank text 422s BEFORE any job is queued (never bill an empty extraction).
    ``source`` concept→CONCEPT, manuscript→DRAFT."""
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="text must be non-empty")
    source_kind = _source_kind(body.source)

    def target(ctx):
        from app.services.table_pipeline import run_canon_extract
        return run_canon_extract(ctx, project_id, text, source_kind, body.source_ref)

    # No project-wide exclusive lock here: concurrent extracts of DISTINCT sections
    # must run in parallel. Double-bill of the SAME text is prevented deeper, by the
    # atomic (source_ref, content_hash) claim in _step_canon_extraction.
    job_id = submit_job("canon.extract", target, project_id=project_id,
                        params={"project_id": project_id, "source": "table"})
    return {"job_id": job_id}
