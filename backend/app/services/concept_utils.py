"""Shared utilities for concept field handling.

Used by orchestrator, generation_service, and prompts modules.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple


def is_empty(value: Any) -> bool:
    """Return True if a concept field value is considered empty/missing."""
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, (list, dict)) and len(value) == 0:
        return True
    return False


def classify_concept_fields(
    existing: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[str]]:
    """Split an existing concept into filled fields and a list of empty field names.

    For nested objects (core_concept, story_arc, world_building, plot) we inspect
    sub-fields so partially-filled objects are handled correctly.
    """
    filled: Dict[str, Any] = {}
    empty: List[str] = []

    simple = [
        "concept",
        "antagonistic_force_map",
        "ending_type",
        "estimated_chapter_count",
    ]
    for key in simple:
        val = existing.get(key)
        if is_empty(val):
            empty.append(key)
        else:
            filled[key] = val

    for key in ("characters", "stakes_ladder", "chapter_breakdown"):
        val = existing.get(key)
        if is_empty(val):
            empty.append(key)
        else:
            filled[key] = val

    nested = {
        "core_concept": ["thematic_question", "core_promise", "central_conflict"],
        "story_arc": ["act_1", "act_2a", "act_2b", "act_3"],
        "world_building": [
            "description",
            "core_rules",
            "society_and_culture",
            "power_structure",
        ],
        "plot": ["setup", "conflict", "climax", "resolution"],
    }
    for key, subkeys in nested.items():
        obj = existing.get(key)
        if is_empty(obj):
            empty.append(key)
            continue
        filled_sub: Dict[str, Any] = {}
        empty_sub: List[str] = []
        for sk in subkeys:
            sv = obj.get(sk) if isinstance(obj, dict) else None
            if is_empty(sv):
                empty_sub.append(sk)
            else:
                filled_sub[sk] = sv
        if filled_sub:
            filled[key] = filled_sub
        if empty_sub:
            empty.append(f"{key}.{','.join(empty_sub)}")

    return filled, empty
