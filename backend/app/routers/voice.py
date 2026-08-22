"""Voice anchors API (Phase 5, voice-studio plan §2 — DM1).

The HTTP surface under ``/projects/{project_id}/voice`` — the Voice rail's
anchor list, the manual-add (writer-pasted prose, lands ``approved``), the
threshold-gated ``voice.propose`` job, and the queue decisions
(approve / reject / retire) plus reorder + digest edit.

This router owns only HTTP translation; all lifecycle logic lives in
``voice_anchor_service`` (the queue-gated state machine mirroring canon). Two
invariants shape it, exactly like ``routers/canon.py``:

* **Refusals are re-read, never 500s.** Service transitions are conditional and
  return ``None`` when they do not apply. The router re-reads the anchor to tell
  the cases apart: a missing anchor is ``404``; an anchor in the wrong state
  (approve/reject a non-proposed, retire a non-approved, a lost reorder race) is
  ``409`` naming the actual state.
* **The propose button has a server twin.** ``voice.propose`` bills, so the rail
  only renders its button past ``VOICE_PROPOSE_THRESHOLD`` words — and this
  endpoint refuses below the threshold with ``422`` BEFORE any job/bill, so the
  gate cannot be forged by hitting the API directly (no dead/forgeable control).

All handlers are sync ``def`` (sync PyMongo throughout) and authorize the
project like ``routers/reviews.py`` via :func:`_project_or_404`.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.config import settings
from app.core.database import db
from app.models.user import User
from app.models.voice import AnchorStatus
from app.routers.auth import get_current_user
from app.services import document_service, voice_anchor_service
from app.services.job_service import submit_job
from app.services.project_helpers import get_project_or_404
from pydantic import BaseModel


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])


# --- request models ----------------------------------------------------------


class AddAnchorRequest(BaseModel):
    text: str


class RejectRequest(BaseModel):
    reason: Optional[str] = None


class ReorderRequest(BaseModel):
    ordered_ids: List[str]


class EditDigestRequest(BaseModel):
    digest: str


# --- helpers -----------------------------------------------------------------


def _project_or_404(project_id: str, current_user: User = Depends(get_current_user)) -> str:
    get_project_or_404(project_id, current_user.id)
    return project_id


def _decide_or_http(project_id: str, anchor_id: str, result: Optional[dict],
                    verb: str) -> dict:
    """Map a conditional-transition result to HTTP. ``None`` re-reads the anchor
    SCOPED to this project: missing (or belonging to another project) -> 404;
    present-in-this-project-but-wrong-state -> 409 naming the state (canon idiom).
    Never a 500. The project-scoped re-read is what makes a cross-project decision
    a clean 404 rather than a misleading 409 (N3)."""
    if result is not None:
        return result
    fresh = voice_anchor_service.get_anchor(anchor_id, project_id)
    if fresh is None:
        raise HTTPException(status_code=404, detail="Anchor not found")
    raise HTTPException(
        status_code=409,
        detail=f"This anchor is {fresh['status']}; it can't be {verb}.",
    )


# --- list + add --------------------------------------------------------------


@router.get("")
def list_anchors(
    project_id: str,
    status: Optional[str] = Query(default=None),
    _pid: str = Depends(_project_or_404),
):
    """Anchors for the project (all, or one lifecycle state via ``?status=``).
    Also reports whether the propose button should render (word-count gate)."""
    status_enum: Optional[AnchorStatus] = None
    if status is not None:
        try:
            status_enum = AnchorStatus(status)
        except ValueError:
            raise HTTPException(status_code=422, detail=f"invalid status: {status}")
    anchors = voice_anchor_service.list_anchors(project_id, status=status_enum)
    manuscript = document_service.get_or_create_manuscript(project_id)
    word_count = int((manuscript or {}).get("word_count", 0) or 0)
    return {
        "anchors": anchors,
        "word_count": word_count,
        "propose_threshold": settings.VOICE_PROPOSE_THRESHOLD,
        "can_propose": word_count >= settings.VOICE_PROPOSE_THRESHOLD,
    }


@router.post("", status_code=201)
def add_anchor(
    project_id: str,
    body: AddAnchorRequest,
    _pid: str = Depends(_project_or_404),
):
    """Add a writer-pasted anchor: lands ``approved`` (writer-owned text); a
    best-effort ``voice.digest`` call fills the one-line style digest on the same
    round-trip. A blank paste 422s before any provider call."""
    if not body.text or not body.text.strip():
        raise HTTPException(status_code=422, detail="text must be non-empty")
    return voice_anchor_service.add_manual_anchor(project_id, body.text)


# --- propose (threshold-gated job) -------------------------------------------


@router.post("/propose", status_code=202)
def propose_anchors(project_id: str, _pid: str = Depends(_project_or_404)):
    """Submit the ``voice.propose`` job (proposed anchors land in the queue).

    Server twin of the rail's button-gating: below ``VOICE_PROPOSE_THRESHOLD``
    words this refuses ``422`` BEFORE any job is submitted — zero bill, and the
    control cannot be forged."""
    manuscript = document_service.get_or_create_manuscript(project_id)
    word_count = int((manuscript or {}).get("word_count", 0) or 0)
    if word_count < settings.VOICE_PROPOSE_THRESHOLD:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Add more writing first — anchors can be proposed once the "
                f"manuscript reaches {settings.VOICE_PROPOSE_THRESHOLD} words "
                f"(currently {word_count})."
            ),
        )

    def target(ctx):
        return voice_anchor_service.propose_anchors(ctx, project_id)

    job_id = submit_job("voice.propose", target, project_id=project_id)
    return {"job_id": job_id}


# --- queue decisions ---------------------------------------------------------


@router.post("/reorder")
def reorder(project_id: str, body: ReorderRequest,
            _pid: str = Depends(_project_or_404)):
    """Reorder the APPROVED anchors. A stale id-set (missing/extra/non-approved
    id) refuses -> 409 (applying it would corrupt the ordering)."""
    result = voice_anchor_service.reorder(project_id, body.ordered_ids)
    if result is None:
        raise HTTPException(
            status_code=409,
            detail="The anchor list changed — reload and reorder again.",
        )
    return {"anchors": result}


@router.post("/{anchor_id}/approve")
def approve(project_id: str, anchor_id: str, _pid: str = Depends(_project_or_404)):
    return _decide_or_http(
        project_id, anchor_id,
        voice_anchor_service.approve_anchor(anchor_id, project_id=project_id),
        "approved",
    )


@router.post("/{anchor_id}/reject")
def reject(project_id: str, anchor_id: str, body: RejectRequest,
           _pid: str = Depends(_project_or_404)):
    return _decide_or_http(
        project_id, anchor_id,
        voice_anchor_service.reject_anchor(anchor_id, reason=body.reason,
                                           project_id=project_id),
        "rejected",
    )


@router.post("/{anchor_id}/retire")
def retire(project_id: str, anchor_id: str, _pid: str = Depends(_project_or_404)):
    return _decide_or_http(
        project_id, anchor_id,
        voice_anchor_service.retire_anchor(anchor_id, project_id=project_id),
        "retired",
    )


@router.patch("/{anchor_id}/digest")
def edit_digest(project_id: str, anchor_id: str, body: EditDigestRequest,
                _pid: str = Depends(_project_or_404)):
    # Scope the existence check to this project: a foreign-project anchor is a
    # 404 here, never editable through the wrong project's URL (N3).
    if voice_anchor_service.get_anchor(anchor_id, project_id) is None:
        raise HTTPException(status_code=404, detail="Anchor not found")
    return voice_anchor_service.edit_digest(anchor_id, body.digest,
                                            project_id=project_id)
