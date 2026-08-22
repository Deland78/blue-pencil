"""Story rail API (Phase 4, story-rail plan §7.3/§9 J7/§1.2/§1.3).

The HTTP surface under ``/projects/{project_id}/story`` — the crystallized
concept document (get-or-create + block autosave under the ``updated_at``
staleness token) and the beats list (add / patch / reorder / delete).

This router owns only HTTP translation; all logic lives in ``concept_service``.
House invariants from §12:

* **Staleness → 409, never a silent clobber.** Concept autosave threads the read
  ``updated_at`` token back unmodified; a mismatch (``StaleSaveError``) maps to
  409 "concept changed under you — reload" so a stale rail save can never delete
  a just-appended crystallize section. The response always carries the NEXT
  token.
* **Beat-set mismatch → 409; unknown → 404.** A reorder whose id-set disagrees
  with the stored beats (``None``) is a stale client view — 409. A missing beat
  on patch/delete is 404, re-read, never a 500.

All handlers are sync ``def`` and authorize the project like ``routers/canon.py``.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.database import db
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import concept_service
from app.services.concept_service import StaleSaveError
from app.services.project_helpers import get_project_or_404


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])

logger = logging.getLogger(__name__)


# --- request models ----------------------------------------------------------


class SaveBlocksRequest(BaseModel):
    blocks: List[dict]
    # REQUIRED (J7 hardening): a token-less save would bypass the staleness
    # guard entirely and could silently delete a just-crystallized AI section.
    # No client exists yet, so the bypass is closed at the schema — the service
    # keeps its Optional compat for internal re-read-first callers only.
    expected_updated_at: datetime


class AddBeatRequest(BaseModel):
    title: str
    summary: str = ""
    kind: Literal["scene", "beat"] = "beat"
    after_id: Optional[str] = None      # insert AFTER this beat; None -> append


class PatchBeatRequest(BaseModel):
    title: Optional[str] = None
    summary: Optional[str] = None
    status: Optional[str] = None
    order: Optional[int] = None
    kind: Optional[Literal["scene", "beat"]] = None


class ReorderBeatsRequest(BaseModel):
    ordered_ids: List[str]


class SaveOutlineRequest(BaseModel):
    # Opaque BlockNote document JSON (GW 3.8). Modeled only as a list of objects;
    # a non-list is a 422 at the schema. The service enforces size + serializability.
    blocks: List[dict]


# --- helpers -----------------------------------------------------------------


def _project_or_404(project_id: str, current_user: User = Depends(get_current_user)) -> str:
    get_project_or_404(project_id, current_user.id)
    return project_id


def _with_id(doc: dict) -> dict:
    """Rename Mongo ``_id`` -> ``id`` for the response (house convention)."""
    doc = dict(doc)
    if "_id" in doc:
        doc["id"] = doc.pop("_id")
    return doc


# --- concept -----------------------------------------------------------------


@router.get("/concept")
def get_concept(project_id: str, _pid: str = Depends(_project_or_404)):
    """The concept doc (idempotently created). ``updated_at`` is the staleness
    token the client echoes back on save."""
    return _with_id(concept_service.get_or_create_concept(project_id))


@router.put("/concept/blocks")
def save_concept_blocks(project_id: str, body: SaveBlocksRequest,
                        _pid: str = Depends(_project_or_404)):
    """Autosave concept blocks (server origin authority + block-granular claim).
    ``expected_updated_at`` is the token the client read; a mismatch is a 409
    ("concept changed under you — reload"). The response carries the next token."""
    try:
        doc = concept_service.save_concept_blocks(
            project_id, body.blocks, expected_updated_at=body.expected_updated_at,
        )
    except StaleSaveError:
        raise HTTPException(
            status_code=409,
            detail="concept changed under you — reload before saving.",
        )
    except ValueError as exc:
        # bad block shape — a caller error, not a 500. NEVER surface the raw
        # message: it can carry pydantic internals, module paths, or plan-§ text
        # (kill-list). Log the detail server-side; return a friendly message.
        logger.warning("concept save rejected for %s: %s", project_id, exc)
        raise HTTPException(
            status_code=422,
            detail="Couldn't save the concept — some content wasn't in a valid shape.",
        )
    return _with_id(doc)


# --- outline (GW 3.8) --------------------------------------------------------


@router.get("/outline")
def get_outline(project_id: str, _pid: str = Depends(_project_or_404)):
    """The BlockNote outline blocks (empty list for a fresh-start project)."""
    return {"blocks": concept_service.get_outline(project_id)}


@router.put("/outline")
def put_outline(project_id: str, body: SaveOutlineRequest,
                _pid: str = Depends(_project_or_404)):
    """Whole-document outline autosave (last-write-wins). A rejected payload is a
    caller error (bad shape / too large) → 422 with a friendly message; the raw
    ValueError never reaches the client (kill-list, like ``save_concept_blocks``)."""
    try:
        saved = concept_service.save_outline(project_id, body.blocks)
    except ValueError as exc:
        logger.warning("outline save rejected for %s: %s", project_id, exc)
        raise HTTPException(
            status_code=422,
            detail="Couldn't save the outline — the content wasn't in a valid shape.",
        )
    return {"blocks": saved}


# --- beats -------------------------------------------------------------------


@router.post("/beats")
def add_beat(project_id: str, body: AddBeatRequest,
             _pid: str = Depends(_project_or_404)):
    if not body.title or not body.title.strip():
        raise HTTPException(status_code=422, detail="beat title must be non-empty")
    result = concept_service.add_beat(
        project_id, body.title, summary=body.summary,
        kind=body.kind, after_id=body.after_id,
    )
    # after_id names a beat that doesn't exist -> the client's view is stale
    if result is None:
        raise HTTPException(status_code=404, detail="Beat not found")
    return result


@router.patch("/beats/{beat_id}")
def patch_beat(project_id: str, beat_id: str, body: PatchBeatRequest,
               _pid: str = Depends(_project_or_404)):
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items()
              if v is not None}
    try:
        updated = concept_service.update_beat(project_id, beat_id, **fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if updated is None:
        raise HTTPException(status_code=404, detail="Beat not found")
    return updated


@router.post("/beats/reorder")
def reorder_beats(project_id: str, body: ReorderBeatsRequest,
                  _pid: str = Depends(_project_or_404)):
    reordered = concept_service.reorder_beats(project_id, body.ordered_ids)
    if reordered is None:
        raise HTTPException(
            status_code=409,
            detail="The beat list changed under you — reload before reordering.",
        )
    return reordered


@router.delete("/beats/{beat_id}")
def delete_beat(project_id: str, beat_id: str,
                _pid: str = Depends(_project_or_404)):
    if not concept_service.delete_beat(project_id, beat_id):
        raise HTTPException(status_code=404, detail="Beat not found")
    return {"deleted": True, "beat_id": beat_id}
