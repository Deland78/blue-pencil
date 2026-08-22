from datetime import datetime, timezone
from typing import List

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError
from pymongo import ReturnDocument

from app.core.database import db
from app.models.project import Project, ProjectCreate
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.project_helpers import serialize_project
from app.services.error_handling import handle_endpoint_errors

import logging
logger = logging.getLogger(__name__)

def _require_db():
    db.ensure_connected()

router = APIRouter(dependencies=[Depends(_require_db)])


# ==============================================================================
# CRUD Operations
# ==============================================================================

@router.post("/", response_model=Project, response_model_by_alias=False)
@handle_endpoint_errors("create_project")
def create_project(project: ProjectCreate, current_user: User = Depends(get_current_user)):
    project_data = project.dict()
    project_data["owner_id"] = current_user.id
    project_data["created_at"] = datetime.now(timezone.utc)
    project_data["updated_at"] = datetime.now(timezone.utc)

    result = db.db.projects.insert_one(project_data)

    created_project = db.db.projects.find_one({"_id": result.inserted_id})
    created_project = serialize_project(created_project)
    return Project(**created_project)

@router.get("/", response_model=List[Project], response_model_by_alias=False)
@handle_endpoint_errors("list_projects")
def list_projects(current_user: User = Depends(get_current_user)):
    _lazy_purge_expired(current_user.id)

    projects_cursor = db.db.projects.find({
        "owner_id": current_user.id,
        "deleted_at": None,
    })
    projects = []
    for p in projects_cursor:
        p = serialize_project(p)
        try:
            projects.append(Project(**p))
        except ValidationError as exc:
            # One malformed legacy doc (e.g. a pre-redesign concept with a
            # string where a dict is expected) must not 500/400 the whole
            # Library list — skip it and log, so every well-formed project
            # still loads. (Without this, the decorator re-raises the raw
            # Pydantic error as a 400 detail — a break AND a raw-error leak.)
            logger.warning(
                "Skipping unparseable project %s in list: %s",
                p.get("id") or p.get("_id"), exc,
            )
    _enrich_library_meta(projects)
    return projects


def _enrich_library_meta(projects: List[Project]) -> None:
    """Populate each project's ``word_count`` (live manuscript count) and
    ``last_edited_at`` (the newest of its manuscript/concept edit stamps) for the
    Library cards + sort (GW3.6 slice 4). ONE batched query over the documents
    collection, not N per-project reads. Best-effort: a project with no docs keeps
    word_count 0 and falls back to its own ``updated_at`` for the edit stamp."""
    if not projects:
        return
    ids = [p.id for p in projects]
    docs = db.db.documents.find(
        {"project_id": {"$in": ids}, "kind": {"$in": ["manuscript", "concept"]}},
        {"project_id": 1, "kind": 1, "updated_at": 1, "word_count": 1, "blocks": 1},
    )
    by_project: dict = {}
    for d in docs:
        by_project.setdefault(d.get("project_id"), {})[d.get("kind")] = d

    for p in projects:
        entry = by_project.get(p.id, {})
        ms = entry.get("manuscript")
        concept = entry.get("concept")
        if ms is not None:
            wc = ms.get("word_count")
            if not isinstance(wc, int):
                wc = sum(len(b.get("text", "").split()) for b in ms.get("blocks", []))
            p.word_count = wc
        stamps = [
            d["updated_at"]
            for d in (ms, concept)
            if d and isinstance(d.get("updated_at"), datetime)
        ]
        try:
            p.last_edited_at = max(stamps) if stamps else p.updated_at
        except TypeError:
            # Defensive: a naive/aware datetime mix from legacy rows — don't 500
            # the whole Library over an ordering quirk; fall back to the project's
            # own stamp.
            p.last_edited_at = p.updated_at


def _lazy_purge_expired(owner_id: str) -> None:
    """Permanently delete projects whose 15-day retention has expired."""
    now = datetime.now(timezone.utc)
    expired = list(db.db.projects.find(
        {
            "owner_id": owner_id,
            "deleted_at": {"$ne": None},
            "delete_scheduled": {"$lt": now},
        },
        {"_id": 1},
    ))
    if not expired:
        return

    expired_ids = [doc["_id"] for doc in expired]

    # Remove from MongoDB (all story data lives in Mongo — no external store)
    db.db.projects.delete_many({"_id": {"$in": expired_ids}})

    logger.info(f"Lazy purge: permanently deleted {len(expired_ids)} expired project(s)")


@router.get("/{project_id}", response_model=Project, response_model_by_alias=False)
@handle_endpoint_errors("get_project")
def get_project(project_id: str, current_user: User = Depends(get_current_user)):
    # Primary lookup with ObjectId
    project = None
    try:
        project = db.db.projects.find_one({
            "_id": ObjectId(project_id),
            "owner_id": current_user.id,
            "deleted_at": None,
        })
    except Exception:
        project = None

    # Fallback lookup if _id was stored as plain string (defensive for legacy data)
    if not project:
        project = db.db.projects.find_one({
            "_id": project_id,
            "owner_id": current_user.id,
            "deleted_at": None,
        })

    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    project = serialize_project(project)
    try:
        return Project(**project)
    except ValidationError as exc:
        # A legacy doc that can't be represented as a Project (e.g. a retired
        # story_type like 'novel' after B4) reads as unavailable BY ID — a clean
        # 404, never a 500/400 that leaks the raw Pydantic error. Mirrors the
        # skip-and-log list_projects does for the same malformation.
        logger.warning(
            "get_project: project %s is unparseable (retired/legacy shape), "
            "treating as not found: %s", project_id, exc,
        )
        raise HTTPException(status_code=404, detail="Project not found")


def _check_story_type_immutability(project_doc: dict, old_type: str, new_type: str):
    """Raise 409 if story_type change is attempted on a project with content."""
    if old_type == new_type:
        return
    outlines = project_doc.get("outlines", [])
    chapters = project_doc.get("chapters", [])
    has_content = bool(outlines) or bool(chapters)
    if has_content:
        raise HTTPException(
            status_code=409,
            detail="Cannot change story_type after outlines or chapters have been generated"
        )


@router.put("/{project_id}", response_model=Project, response_model_by_alias=False)
@handle_endpoint_errors("update_project")
def update_project(project_id: str, project_update: ProjectCreate, current_user: User = Depends(get_current_user)):
    existing = db.db.projects.find_one({"_id": ObjectId(project_id), "owner_id": current_user.id})
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found")

    old_type = existing.get("story_type", "short_story")
    new_type = project_update.story_type.value
    _check_story_type_immutability(existing, old_type, new_type)

    update_data = project_update.dict()
    update_data["updated_at"] = datetime.now(timezone.utc)

    db.db.projects.update_one(
        {"_id": ObjectId(project_id)},
        {"$set": update_data}
    )

    project = db.db.projects.find_one({"_id": ObjectId(project_id)})
    project = serialize_project(project)
    return Project(**project)


class UpdateTitleRequest(BaseModel):
    title: str


@router.patch("/{project_id}", response_model=Project, response_model_by_alias=False)
@handle_endpoint_errors("rename_project")
def rename_project(project_id: str, body: UpdateTitleRequest,
                   current_user: User = Depends(get_current_user)):
    """GW 3.8 PR2: a narrow title-only rename. Unlike ``PUT /{project_id}`` this
    touches nothing but ``title`` (+ ``updated_at``) — no full ``ProjectCreate``
    body, no story-type immutability check. Owner-scoped; 404 for a missing/other
    -user's project; 422 for a blank title."""
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="A story needs a title.")
    try:
        oid = ObjectId(project_id)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Project not found")
    updated = db.db.projects.find_one_and_update(
        {"_id": oid, "owner_id": current_user.id},
        {"$set": {"title": title, "updated_at": datetime.now(timezone.utc)}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Project not found")
    return Project(**serialize_project(updated))
