"""Set label/category/feedback annotations on a ledger row (GW3 Phase 5, Binding 1).

The Trace Ledger lets the writer mark a row ``good``/``bad``, tag it with a
category from the stored set (:mod:`ledger_categories_service`), and leave up to
500 chars of feedback on the prompt and/or the output. This is a PARTIAL update:
only the fields explicitly passed are written (a ``_UNSET`` sentinel distinguishes
"leave alone" from an explicit ``None`` that clears the field).

Validation raises ``ValueError`` (the studio router maps that to 422) — invalid
input must never be silently stored. A missing/unknown ``entry_id`` is a no-op
(``None``). DB errors are swallowed (best-effort, like the ledger).
"""
from __future__ import annotations

import logging
from typing import Optional

from pymongo import ReturnDocument

from app.core.database import db
from app.services import ledger_categories_service

logger = logging.getLogger(__name__)

COLLECTION = "ledger_entries"
MAX_FEEDBACK_CHARS = 500
_VALID_LABELS = {"good", "bad"}
_UNSET = object()


def set_annotation(
    entry_id: Optional[str],
    *,
    label=_UNSET,
    category=_UNSET,
    prompt_feedback=_UNSET,
    output_feedback=_UNSET,
) -> Optional[dict]:
    """Partial ``$set`` of the annotation fields explicitly provided.

    - ``label`` must be ``good`` | ``bad`` | ``None`` (else ``ValueError``).
    - ``category`` must be a member of the stored category set, or ``None``/blank
      to clear it (an unknown category is a ``ValueError``).
    - ``prompt_feedback`` / ``output_feedback`` are capped at
      :data:`MAX_FEEDBACK_CHARS` (else ``ValueError``).

    Validation runs BEFORE any DB touch, so a bad value always raises even for a
    missing id. Returns the updated row (public ``id`` shape) or ``None`` when the
    id is missing/unknown or nothing was provided to set.
    """
    set_fields: dict = {}

    if label is not _UNSET:
        if label is not None and label not in _VALID_LABELS:
            raise ValueError(f"label must be good|bad|None (got {label!r})")
        set_fields["label"] = label

    if category is not _UNSET:
        if category not in (None, ""):
            if category not in ledger_categories_service.get_categories():
                raise ValueError(f"unknown ledger category: {category!r}")
            set_fields["category"] = category
        else:
            set_fields["category"] = None

    for field, value in (("prompt_feedback", prompt_feedback),
                         ("output_feedback", output_feedback)):
        if value is not _UNSET:
            if value is not None and len(value) > MAX_FEEDBACK_CHARS:
                raise ValueError(
                    f"{field} capped at {MAX_FEEDBACK_CHARS} chars "
                    f"(got {len(value)})"
                )
            set_fields[field] = value

    if not entry_id or not set_fields:
        return None
    try:
        if db.db is None:
            return None
        doc = db.db[COLLECTION].find_one_and_update(
            {"_id": entry_id},
            {"$set": set_fields},
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None
        doc = dict(doc)
        doc["id"] = doc.pop("_id", None)
        return doc
    except Exception:
        logger.warning("ledger annotation write failed (non-fatal)", exc_info=True)
        return None
