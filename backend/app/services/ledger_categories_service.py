"""Trace-Ledger category set — a NEW stored taxonomy (GW3 Phase 5, Binding 1).

This is the extensible category set the writer labels ledger rows with. It is
DELIBERATELY SEPARATE from the calibration ``EvalDimension`` enum
(``models/calibration.py``): the two overlap by coincidence only and never
reference each other. Stored as ONE doc ``{_id:"__set__", categories:[...]}`` in
the ``ledger_categories`` collection, seeded with the five spec categories
(§6.2) on first read and extended by the writer.

Best-effort DB guard like ``ledger.py``: a disconnected (``db.db is None``) or
transiently unreachable Mongo degrades to the seed list rather than raising — a
category lookup must never break a label edit.
"""
from __future__ import annotations

import logging

from app.core.database import db

logger = logging.getLogger(__name__)

COLLECTION = "ledger_categories"
_DOC_ID = "__set__"

# The five seeded ledger categories (spec §6.2). SEPARATE from EvalDimension —
# do not unify (Binding 1).
SEED_CATEGORIES = [
    "voice",
    "structure_tension",
    "character",
    "continuity_canon",
    "instruction_following",
]


def _normalize(name: str) -> str:
    """Slug a category name so dedup is case/whitespace-insensitive: lowercased,
    trimmed, inner runs of whitespace collapsed to a single underscore. ``"Voice"``
    and ``"structure tension"`` normalize onto the seeded ``voice`` /
    ``structure_tension`` so a re-add is a no-op."""
    return "_".join(str(name).strip().lower().split())


def get_categories() -> list[str]:
    """The current category set, upsert-seeding the five spec categories on first
    read. Best-effort: a missing/erroring DB returns the seed list (unpersisted)."""
    try:
        if db.db is None:
            return list(SEED_CATEGORIES)
        doc = db.db[COLLECTION].find_one({"_id": _DOC_ID})
        if doc is None:
            # Seed on first read. $setOnInsert so a racing concurrent seed can't
            # clobber a set that already grew between the read and this write.
            db.db[COLLECTION].update_one(
                {"_id": _DOC_ID},
                {"$setOnInsert": {"categories": list(SEED_CATEGORIES)}},
                upsert=True,
            )
            fresh = db.db[COLLECTION].find_one({"_id": _DOC_ID})
            return list((fresh or {}).get("categories") or SEED_CATEGORIES)
        return list(doc.get("categories") or [])
    except Exception:
        logger.warning("ledger categories read failed (non-fatal)", exc_info=True)
        return list(SEED_CATEGORIES)


def add_category(name: str) -> list[str]:
    """Add a category (normalized, deduped via ``$addToSet``) and return the full
    set. A blank/whitespace-only name is a no-op. Seeds first so the set always
    carries the five spec categories. Best-effort — a DB error returns the seed
    list rather than raising."""
    normalized = _normalize(name)
    try:
        if db.db is None:
            return list(SEED_CATEGORIES)
        get_categories()  # ensure the doc exists + is seeded
        if normalized:
            db.db[COLLECTION].update_one(
                {"_id": _DOC_ID},
                {"$addToSet": {"categories": normalized}},
                upsert=True,
            )
        doc = db.db[COLLECTION].find_one({"_id": _DOC_ID})
        return list((doc or {}).get("categories") or [])
    except Exception:
        logger.warning("ledger add category failed (non-fatal)", exc_info=True)
        return list(SEED_CATEGORIES)
