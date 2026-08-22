"""Manuscript document + generic doc-version API (Phase 1 + GW3.3, docs/fdd.md §2.2/§2.7/§6).

Two HTTP surfaces live in this one file:

* the manuscript **document** — get-or-create + block autosave — mounted at
  ``/projects/{project_id}/manuscript`` (``router``);
* the generic **version history** for a doc kind — snapshot / list / get / diff /
  restore — mounted at ``/projects/{project_id}/docs/{kind}`` with ``kind`` a
  ``Literal["manuscript", "concept"]`` path param (``versions_router``). The old
  ``/manuscript/snapshot|versions|diff|restore`` routes were removed in GW3.3
  (spec §4): there is ONE version surface for both kinds now.

Both are **thin** layers over ``document_service`` — they own only the HTTP
translation, never business logic:

* get-or-create on first access,
* ``ValueError`` (invalid block shape) -> 422,
* ``None`` (missing version) -> 404,
* ``_id`` -> ``id`` in responses (same convention as app/routers/jobs.py).

All handlers are sync ``def`` — the app uses sync PyMongo throughout.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.config import settings
from app.core.database import db
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import document_service
from app.services.project_helpers import get_project_or_404


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])
# The generic version surface (spec §4), mounted at /projects/{project_id}/docs/{kind}.
versions_router = APIRouter(dependencies=[Depends(_require_db)])
# Per-story .gwstory export/import (GW 3.7 PR2, spec §6), mounted at /documents.
sync_router = APIRouter(dependencies=[Depends(_require_db)])


class SaveBlocksRequest(BaseModel):
    blocks: List[dict]
    # Frozen-contract ADDENDUM (Phase 4 J8, additive + optional — no existing
    # shape changes): when the client echoes the ``updated_at`` it last read,
    # the save is CAS-guarded and a mismatch 409s instead of silently deleting
    # whatever landed in between (an expand job's ai_draft blocks). Omitted →
    # the historical unconditional PUT (Phase-1/2 compat).
    expected_updated_at: Optional[datetime] = None


class SnapshotRequest(BaseModel):
    name: Optional[str] = None
    # A find-&-replace-all about to run snapshots first (DM4) — an AUTO row in its
    # own pruned pool, not a never-pruned manual save. Only this reason is valid.
    reason: Optional[Literal["replace_all"]] = None


class RestoreRequest(BaseModel):
    number: int


def _with_id(doc: dict) -> dict:
    """Rename Mongo ``_id`` -> ``id`` for the response (jobs.py convention)."""
    doc = dict(doc)
    doc["id"] = doc.pop("_id")
    return doc


def _project_or_404(project_id: str, current_user: User = Depends(get_current_user)) -> str:
    """Resolve + authorize the project; 404 if it doesn't exist for this user."""
    get_project_or_404(project_id, current_user.id)
    return project_id


# --- the manuscript document surface (/projects/{project_id}/manuscript) ------


@router.get("")
def get_manuscript(project_id: str, _pid: str = Depends(_project_or_404)):
    return _with_id(document_service.get_or_create_manuscript(project_id))


@router.put("")
def save_manuscript(project_id: str, body: SaveBlocksRequest, _pid: str = Depends(_project_or_404)):
    try:
        doc = document_service.save_blocks(
            project_id, body.blocks, expected_updated_at=body.expected_updated_at,
        )
    except document_service.StaleSaveError:
        raise HTTPException(
            status_code=409,
            detail="manuscript changed under you — reload before saving.",
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return _with_id(doc)


# --- the generic version surface (/projects/{project_id}/docs/{kind}) ----------
# ``kind`` rides in from the mount prefix's path param (exactly as ``project_id``
# does); the ``Literal`` yields a 422 for any kind other than manuscript/concept.
# Every handler threads ``doc_kind=kind`` into the shared version engine.


@versions_router.post("/snapshot")
def create_snapshot(
    project_id: str,
    kind: Literal["manuscript", "concept"],
    body: SnapshotRequest = SnapshotRequest(),
    _pid: str = Depends(_project_or_404),
):
    return _with_id(document_service.snapshot(project_id, body.name,
                                              reason=body.reason, doc_kind=kind))


@versions_router.get("/versions")
def list_versions(project_id: str, kind: Literal["manuscript", "concept"],
                  _pid: str = Depends(_project_or_404)):
    return [_with_id(v) for v in document_service.list_versions(project_id, doc_kind=kind)]


@versions_router.get("/versions/{number}")
def get_version(project_id: str, kind: Literal["manuscript", "concept"], number: int,
                _pid: str = Depends(_project_or_404)):
    version = document_service.get_version(project_id, number, doc_kind=kind)
    if version is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return _with_id(version)


@versions_router.get("/diff")
def diff(project_id: str, kind: Literal["manuscript", "concept"], from_n: int, to_n: int,
         _pid: str = Depends(_project_or_404)):
    ops = document_service.diff_versions(project_id, from_n, to_n, doc_kind=kind)
    if ops is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return ops


@versions_router.post("/restore")
def restore(project_id: str, kind: Literal["manuscript", "concept"], body: RestoreRequest,
            _pid: str = Depends(_project_or_404)):
    try:
        doc = document_service.restore(project_id, body.number, doc_kind=kind)
    except document_service.StaleFixError:
        raise HTTPException(
            status_code=409,
            detail=f"The {kind} changed under you while restoring — reload and retry.",
        )
    if doc is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return _with_id(doc)


# --- per-story .gwstory export/import (GW 3.7 PR2, spec §6) --------------------
# Mounted at /documents. Manuscript-only; matches by project _id; import lands
# non-destructively as a new DocVersion(kind=import). Adds NO AI call / no ledger.


def _slugify(title: str) -> str:
    """A filesystem-friendly slug for the download filename (spec §6.3)."""
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")
    return slug or "story"


@sync_router.get("/{project_id}/export")
def export_story(project_id: str):
    """Return the project's manuscript as a downloadable ``.gwstory`` file.

    Read-only; the timestamp is stamped HERE and passed into the pure
    ``build_export`` helper. 404 when the project/manuscript is absent.
    """
    now = datetime.now(timezone.utc)
    payload = document_service.build_export(
        project_id,
        exported_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        source_label=settings.LOCAL_USERNAME or None,
    )
    if payload is None:
        raise HTTPException(status_code=404, detail="Story not found")
    filename = f"{_slugify(payload['project'].get('title', ''))}-{now.strftime('%Y-%m-%d')}.gwstory"
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@sync_router.post("/import")
def import_story(
    payload: dict = Body(...),
    current_user: User = Depends(get_current_user),
):
    """Import a parsed ``.gwstory`` payload (spec §6.4). 422 (no partial write) on
    a bad format/version, oversized file, or invalid block; otherwise returns the
    action taken (`version_added` / `no_change` / `story_created`)."""
    try:
        return document_service.import_story(
            payload,
            imported_at=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            owner_id=current_user.id,
        )
    except document_service.ImportValidationError as e:
        raise HTTPException(status_code=422, detail=str(e))
