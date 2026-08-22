"""Lookback learning loop — record and query continuity misses (MongoDB)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.database import db
from app.models.lookback_miss import LookbackMissCreate, MissCategory

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Serialization helper (ObjectId -> str), matches calibration_service pattern
# ---------------------------------------------------------------------------

def _serialize_doc(doc: dict) -> dict:
    if not doc:
        return doc
    if "_id" in doc:
        doc["_id"] = str(doc["_id"])
    return doc


# ---------------------------------------------------------------------------
# record_miss
# ---------------------------------------------------------------------------

def record_miss(data: LookbackMissCreate) -> dict:
    """Insert a lookback miss into MongoDB.

    Args:
        data: Validated miss creation payload.

    Returns:
        Serialized document with ``_id`` as string.
    """
    now = datetime.now(timezone.utc)
    doc = data.model_dump()
    # Store enum value as plain string for MongoDB
    doc["category"] = data.category.value
    doc["reflected"] = False
    doc["created_at"] = now

    result = db.db.lookback_misses.insert_one(doc)
    created = db.db.lookback_misses.find_one({"_id": result.inserted_id})

    return _serialize_doc(created)


# ---------------------------------------------------------------------------
# get_misses
# ---------------------------------------------------------------------------

def get_misses(
    *,
    project_id: Optional[str] = None,
    reflected: Optional[bool] = None,
    category: Optional[MissCategory] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[dict]:
    """Query lookback misses with optional filters.

    Returns:
        List of serialized miss documents, sorted by created_at descending.
    """
    query: Dict[str, Any] = {}
    if project_id is not None:
        query["project_id"] = project_id
    if reflected is not None:
        query["reflected"] = reflected
    if category is not None:
        query["category"] = category.value

    docs = (
        db.db.lookback_misses.find(query)
        .sort("created_at", -1)
        .skip(offset)
        .limit(limit)
    )
    return [_serialize_doc(d) for d in docs]
