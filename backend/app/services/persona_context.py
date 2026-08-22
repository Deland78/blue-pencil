"""Shared best-effort persona-context loaders (GW3 Phase 2, Group M).

Both the review pipeline and the Table Read persona prompts need the house
calibration rules + passages and the writer's approved voice anchors as OPTIONAL
prompt context: a lookup failure (a non-ObjectId project id in a unit test, a
down collection) must degrade to empty rather than fail the job. This module is
the ONE home for that best-effort load so ``review_pipeline`` and
``table_prompts`` can't drift apart.

Service *modules* are imported (not their functions), so a test that patches
``calibration_service.get_applicable_rules`` / ``voice_anchor_service.approved_anchors``
(the module object is shared process-wide) still intercepts the call made here.
"""
from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from app.services import calibration_service, voice_anchor_service

logger = logging.getLogger(__name__)

# The calibration-example cap both callers used.
_CALIBRATION_EXAMPLE_LIMIT = 12


def load_calibration(
    genres: Optional[List[str]], project_id: str
) -> Tuple[List[dict], List[dict]]:
    """House rules + calibration passages for a project (best-effort).

    ``genres`` is the project's genre list (each caller resolves it its own way —
    the review pipeline reads it from Mongo, the table prompts from the project
    dict). A lookup failure degrades to ``([], [])`` so a review/turn never fails
    just because optional calibration context couldn't be read.
    """
    try:
        rules = calibration_service.get_applicable_rules(
            genres=genres or [], project_id=project_id
        )
        examples = calibration_service.list_calibration_examples(
            limit=_CALIBRATION_EXAMPLE_LIMIT
        )
        return rules, examples
    except Exception:
        logger.warning("Calibration load failed (non-fatal)", exc_info=True)
        return [], []


def load_voice_anchors(project_id: str) -> List[dict]:
    """The project's APPROVED voice anchors (best-effort). ``approved_anchors`` is
    the single shared injection filter, so the exemplar block is identical on the
    review and table surfaces. A lookup failure degrades to ``[]``."""
    try:
        return voice_anchor_service.approved_anchors(project_id)
    except Exception:
        logger.warning("Voice anchor load failed (non-fatal)", exc_info=True)
        return []
