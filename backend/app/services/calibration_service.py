"""CRUD for calibration examples and editorial rules (MongoDB)."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from bson import ObjectId
from bson.errors import InvalidId

from app.core.database import db
from app.models.calibration import (
    CalibrationExampleCreate,
    CalibrationExampleUpdate,
    EditorialRuleCreate,
    EditorialRuleUpdate,
    EvalDimension,
    ScopeLevel,
    SourceType,
)

logger = logging.getLogger(__name__)


def _validate_object_id(id_str: str) -> ObjectId:
    """Parse a string as ObjectId or raise 400."""
    try:
        return ObjectId(id_str)
    except (InvalidId, TypeError):
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=f"Invalid ID format: {id_str}")


def _serialize_doc(doc: dict) -> dict:
    """Convert ObjectId fields to strings for Pydantic."""
    if not doc:
        return doc
    if "_id" in doc:
        doc["_id"] = str(doc["_id"])
    prov = doc.get("provenance")
    if prov and "project_id" in prov and prov["project_id"]:
        prov["project_id"] = str(prov["project_id"])
    scope = doc.get("scope")
    if scope and "project_id" in scope and scope["project_id"]:
        scope["project_id"] = str(scope["project_id"])
    return doc


# --- CalibrationExample CRUD ---


def create_calibration_example(data: CalibrationExampleCreate) -> dict:
    now = datetime.now(timezone.utc)
    doc = data.dict()
    doc["created_at"] = now
    doc["updated_at"] = now
    doc["embedding_id"] = None

    result = db.db.calibration_examples.insert_one(doc)
    created = db.db.calibration_examples.find_one({"_id": result.inserted_id})

    return _serialize_doc(created)


def get_calibration_example(example_id: str) -> Optional[dict]:
    doc = db.db.calibration_examples.find_one({"_id": _validate_object_id(example_id)})
    return _serialize_doc(doc) if doc else None


def list_calibration_examples(
    *,
    dimension: Optional[EvalDimension] = None,
    score_min: Optional[float] = None,
    score_max: Optional[float] = None,
    source_type: Optional[SourceType] = None,
    genre: Optional[str] = None,
    project_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[dict]:
    query: Dict[str, Any] = {}
    if dimension:
        query["dimension"] = dimension.value
    if score_min is not None or score_max is not None:
        query["score"] = {}
        if score_min is not None:
            query["score"]["$gte"] = score_min
        if score_max is not None:
            query["score"]["$lte"] = score_max
    if source_type:
        query["provenance.source_type"] = source_type.value
    if genre:
        query["genre"] = genre
    if project_id:
        query["provenance.project_id"] = project_id

    docs = (
        db.db.calibration_examples.find(query)
        # ``_id`` tiebreaker: batch-seeded examples share one updated_at, and a
        # tie without a secondary key has unspecified order — which would make
        # the cached persona substrate (GW3.2 prompt caching) wobble across
        # turns and silently miss the cache. Ties only; never changes WHICH
        # docs are returned.
        .sort([("updated_at", -1), ("_id", 1)])
        .skip(offset)
        .limit(limit)
    )
    return [_serialize_doc(d) for d in docs]


def update_calibration_example(example_id: str, data: CalibrationExampleUpdate) -> Optional[dict]:
    updates = data.dict(exclude_unset=True)
    if not updates:
        return get_calibration_example(example_id)
    updates["updated_at"] = datetime.now(timezone.utc)
    db.db.calibration_examples.update_one(
        {"_id": _validate_object_id(example_id)}, {"$set": updates}
    )
    return get_calibration_example(example_id)


def delete_calibration_example(example_id: str) -> bool:
    result = db.db.calibration_examples.delete_one({"_id": _validate_object_id(example_id)})
    return result.deleted_count > 0


# --- EditorialRule CRUD ---


def create_editorial_rule(data: EditorialRuleCreate) -> dict:
    now = datetime.now(timezone.utc)
    doc = data.dict()
    doc["created_at"] = now
    doc["updated_at"] = now
    doc["embedding_id"] = None

    result = db.db.editorial_rules.insert_one(doc)
    created = db.db.editorial_rules.find_one({"_id": result.inserted_id})

    return _serialize_doc(created)


def get_editorial_rule(rule_id: str) -> Optional[dict]:
    doc = db.db.editorial_rules.find_one({"_id": _validate_object_id(rule_id)})
    return _serialize_doc(doc) if doc else None


def list_editorial_rules(
    *,
    scope_level: Optional[ScopeLevel] = None,
    dimension: Optional[EvalDimension] = None,
    genre: Optional[str] = None,
    project_id: Optional[str] = None,
    chapter_number: Optional[int] = None,
    active_only: bool = True,
    limit: int = 200,
    offset: int = 0,
) -> List[dict]:
    query: Dict[str, Any] = {}
    if active_only:
        query["active"] = True
    if scope_level:
        query["scope.level"] = scope_level.value
    if dimension:
        query["dimension"] = dimension.value
    if genre:
        query["scope.genre"] = {"$regex": f"^{re.escape(genre)}$", "$options": "i"}
    if project_id:
        query["scope.project_id"] = project_id
    if chapter_number is not None:
        query["scope.chapter_number"] = chapter_number

    docs = (
        db.db.editorial_rules.find(query)
        .sort("created_at", -1)
        .skip(offset)
        .limit(limit)
    )
    return [_serialize_doc(d) for d in docs]


def update_editorial_rule(rule_id: str, data: EditorialRuleUpdate) -> Optional[dict]:
    updates = data.dict(exclude_unset=True)
    if not updates:
        return get_editorial_rule(rule_id)
    updates["updated_at"] = datetime.now(timezone.utc)
    db.db.editorial_rules.update_one(
        {"_id": _validate_object_id(rule_id)}, {"$set": updates}
    )
    return get_editorial_rule(rule_id)


def delete_editorial_rule(rule_id: str) -> bool:
    result = db.db.editorial_rules.delete_one({"_id": _validate_object_id(rule_id)})
    return result.deleted_count > 0


def get_applicable_rules(
    genres: List[str],
    project_id: Optional[str] = None,
    chapter_number: Optional[int] = None,
) -> List[dict]:
    """Get all rules applicable to a given context (union of scopes)."""
    query = {
        "active": True,
        "$or": [
            {"scope.level": "universal"},
            {"scope.level": "genre", "scope.genre": {"$in": genres}},
        ],
    }
    if project_id:
        query["$or"].append({"scope.level": "project", "scope.project_id": project_id})
        if chapter_number is not None:
            query["$or"].append({
                "scope.level": "chapter",
                "scope.project_id": project_id,
                "scope.chapter_number": chapter_number,
            })

    # ``_id`` tiebreaker: every universal rule ties on scope.level, and a tie
    # without a secondary key has unspecified order — which would make the
    # cached persona substrate (GW3.2 prompt caching) wobble across turns and
    # silently miss the cache. Ties only; never changes WHICH docs are returned.
    docs = db.db.editorial_rules.find(query).sort([("scope.level", 1), ("_id", 1)])
    return [_serialize_doc(d) for d in docs]
