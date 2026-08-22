"""Shared project lookup and serialization helpers."""
import logging
from bson import ObjectId
from fastapi import HTTPException

from app.core.database import db

logger = logging.getLogger(__name__)


def get_project_or_404(project_id: str, owner_id: str) -> dict:
    """Fetch a project by ID and owner, or raise 404/400."""
    try:
        project = db.db.projects.find_one(
            {"_id": ObjectId(project_id), "owner_id": owner_id}
        )
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        return project
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid project ID")


def serialize_project(project: dict) -> dict:
    """Serialize MongoDB ObjectIds to strings in project and nested arrays."""
    project["_id"] = str(project["_id"])
    project["id"] = project["_id"]

    return project
