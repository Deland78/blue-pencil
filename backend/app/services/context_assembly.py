"""Assemble enriched context for writer and editor prompts.

Uses calibration data (examples + rules) and continuity data (entity /
foreshadowing registries) from MongoDB.

Two entry points:
- assemble_writer_context(): quality anchors (7+ scored), positive guidance only,
  continuity context.  Does NOT include deduction rules or low-scored examples —
  we don't want to prime the writer with bad prose or punitive language.
- assemble_evaluation_context(): full-range examples (1-10), ALL rules including
  deduction rules, continuity brief with lookback instructions.
"""
from __future__ import annotations

import logging
from typing import List

from app.core.database import db
from app.models.calibration import EvalDimension
from app.services import calibration_service
from app.services.memory_service import memory_service
from app.services.retrospective_service import (
    format_retrospective_for_writer,
    get_latest_retrospective,
)

logger = logging.getLogger(__name__)


def assemble_writer_context(
    *,
    genres: List[str],
    project_id: str,
    chapter_number: int,
    scene_description: str,
) -> str:
    """Build enriched context for the writer agent.

    Includes:
    - Quality anchors (scored 7+ examples, no low-scored examples)
    - Positive guidance rules (no deduction rules, no lookback triggers)
    - Continuity context (entity states, open foreshadowing)
    """
    sections: List[str] = []

    # 1. Quality anchors (7+ only — don't prime writer with bad prose)
    examples = calibration_service.list_calibration_examples(
        score_min=7.0, limit=15,
    )
    if examples:
        lines = [
            "## QUALITY ANCHORS",
            "These passages represent the quality level to aim for:",
            "",
        ]
        for ex in examples[:10]:
            lines.append(
                f"[{ex.get('dimension', '')} — {ex.get('score', '')}/10]: {ex.get('passage', ex.get('content', ''))}"
            )
            if ex.get("annotation"):
                lines.append(f"  Why this score: {ex['annotation']}")
            lines.append("")
        sections.append("\n".join(lines))

    # 2. Positive guidance rules (exclude deduction and lookback_trigger rules)
    rules = calibration_service.get_applicable_rules(
        genres=genres, project_id=project_id, chapter_number=chapter_number,
    )
    guidance_rules = [
        r for r in rules
        if r.get("rule_type") not in ("deduction", "lookback_trigger")
    ]
    if guidance_rules:
        lines = ["## EDITORIAL GUIDANCE", ""]
        for r in guidance_rules:
            lines.append(f"- [{r['dimension']}] {r['rule']}")
        sections.append("\n".join(lines))

    # 3. Continuity context
    continuity = _build_continuity_brief(project_id, chapter_number)
    if continuity:
        sections.append(continuity)

    # 4. Retrospective findings (if available)
    retro_brief = _build_retrospective_brief(project_id)
    if retro_brief:
        sections.append(retro_brief)

    return "\n\n".join(sections)



# Dimensions relevant to structural content (concepts, outlines).
# Prose-level dimensions (craft, voice_originality) are excluded because
# concepts/outlines are blueprints, not narrative prose.
_STRUCTURAL_DIMENSIONS = {"structure_tension", "character_agency", "genre_promise"}


def assemble_evaluation_context(
    *,
    genres: List[str],
    project_id: str,
    chapter_number: int,
    draft_text: str,
    content_type: str = "prose",
) -> str:
    """Build enriched context for the editor/evaluator agent.

    Includes:
    - Full-range calibration examples (1-10 scores for taste anchoring)
    - All applicable rules (including deduction rules with penalties)
    - Continuity brief for lookback verification

    Args:
        content_type: One of "prose" (default — all rules/examples),
            "concept", or "outline" (structural content — filters out
            prose-level craft and voice rules/examples).
    """
    is_structural = content_type in ("concept", "outline")
    sections: List[str] = []

    # 1. Full-range calibration examples (editor sees the whole spectrum)
    # For structural content, only include structure/character/genre examples
    examples = calibration_service.list_calibration_examples(limit=25)
    if is_structural:
        examples = [e for e in examples if e.get("dimension") in _STRUCTURAL_DIMENSIONS]
    if examples:
        lines = [
            "## CALIBRATION EXAMPLES",
            "These scored passages represent the user's taste. "
            "Use them to calibrate your scoring:",
            "",
        ]
        for ex in examples[:15]:
            lines.append(
                f"[{ex.get('dimension', '')} — {ex.get('score', '')}/10]: {ex.get('passage', ex.get('content', ''))}"
            )
            if ex.get("annotation"):
                lines.append(f"  Annotation: {ex['annotation']}")
            lines.append("")
        sections.append("\n".join(lines))

    # 2. All applicable rules (including deduction rules)
    # For structural content, filter out prose-level rules (craft, voice)
    rules = calibration_service.get_applicable_rules(
        genres=genres, project_id=project_id, chapter_number=chapter_number,
    )
    if is_structural:
        rules = [r for r in rules if r.get("dimension") in _STRUCTURAL_DIMENSIONS]
    if rules:
        lines = ["## EDITORIAL RULES", "Apply these rules during your review:", ""]
        for r in rules:
            prefix = ""
            if r.get("rule_type") == "deduction" and r.get("penalty_points"):
                prefix = f"DEDUCTION (-{r['penalty_points']} pts): "
            elif r.get("rule_type") == "lookback_trigger":
                prefix = "LOOKBACK: "
            lines.append(f"- [{r['dimension']}] {prefix}{r['rule']}")
        sections.append("\n".join(lines))

    # 3. Continuity brief for lookback
    continuity = _build_continuity_brief(project_id, chapter_number)
    if continuity:
        sections.append(continuity)

    return "\n\n".join(sections)


def assemble_dimension_context(
    *,
    dimension: str,
    genres: List[str],
    project_id: str,
    chapter_number: int,
    draft_text: str,
) -> str:
    """Build context scoped to a single evaluation dimension.

    Used by parallel dimension evaluators so each evaluator only sees
    calibration data relevant to its dimension.  Unlike the writer context,
    this *includes* deduction rules — evaluators need penalty information.

    Returns an empty string when there is no data at all.
    """
    sections: List[str] = []

    # 1. Calibration examples filtered to the target dimension
    #    Cap at 5 examples to keep evaluator prompts under ~8K chars.
    _MAX_EXAMPLES = 5
    examples = calibration_service.list_calibration_examples(
        dimension=EvalDimension(dimension), limit=_MAX_EXAMPLES,
    )
    if examples:
        lines = [
            f"## CALIBRATION EXAMPLES ({dimension})",
            "These scored passages represent the user's taste for this dimension. "
            "Use them to calibrate your scoring:",
            "",
        ]
        for ex in examples[:_MAX_EXAMPLES]:
            lines.append(
                f"[{ex.get('dimension', dimension)} — {ex.get('score', '')}/10]: {ex.get('passage', ex.get('content', ''))}"
            )
            if ex.get("annotation"):
                lines.append(f"  Annotation: {ex['annotation']}")
            lines.append("")
        sections.append("\n".join(lines))

    # 2. Rules filtered to the target dimension (includes deductions)
    all_rules = calibration_service.get_applicable_rules(
        genres=genres, project_id=project_id, chapter_number=chapter_number,
    )
    dim_rules = [r for r in all_rules if r.get("dimension") == dimension]
    if dim_rules:
        lines = [
            f"## EDITORIAL RULES ({dimension})",
            "Apply these rules during your review:",
            "",
        ]
        for r in dim_rules:
            prefix = ""
            if r.get("rule_type") == "deduction" and r.get("penalty_points"):
                prefix = f"DEDUCTION (-{r['penalty_points']} pts): "
            elif r.get("rule_type") == "lookback_trigger":
                prefix = "LOOKBACK: "
            lines.append(f"- {prefix}{r['rule']}")
        sections.append("\n".join(lines))

    # 3. Continuity brief (shared across dimensions)
    continuity = _build_continuity_brief(project_id, chapter_number)
    if continuity:
        sections.append(continuity)

    result = "\n\n".join(sections)
    # Hard cap: if context still too large, truncate to avoid eval timeouts
    _MAX_CONTEXT_CHARS = 8_000
    if len(result) > _MAX_CONTEXT_CHARS:
        logger.warning(
            "Dimension context for %s truncated: %d -> %d chars",
            dimension, len(result), _MAX_CONTEXT_CHARS,
        )
        result = result[:_MAX_CONTEXT_CHARS]
    return result


def _build_continuity_brief(project_id: str, chapter_number: int) -> str:
    """Assemble continuity context from the MongoDB entity/foreshadowing registries.

    Returns an empty string when there is no continuity data — we don't
    want to inject empty sections or meaningless lookback instructions
    when there's nothing to verify against.
    """
    lines = ["## CONTINUITY BRIEF", ""]
    has_data = False

    # Entity registry (MongoDB)
    try:
        entities = memory_service.get_entity_registry(project_id)
        if entities:
            has_data = True
            lines.append("### Established entities:")
            for ent in entities:
                name = ent.get("entity_name", "Unknown")
                fields = {
                    k: v for k, v in ent.items()
                    if k not in ("_id", "project_id", "entity_name", "updated_at")
                }
                if fields:
                    field_str = ", ".join(f"{k}: {v}" for k, v in fields.items())
                    lines.append(f"- **{name}**: {field_str}")
                else:
                    lines.append(f"- **{name}**")
            lines.append("")
    except Exception as exc:
        logger.warning("Entity registry lookup failed: %s", exc)

    # Open foreshadowing
    try:
        foreshadowing = memory_service.get_foreshadowing_registry(project_id)
        open_items = [f for f in foreshadowing if f.get("status") == "open"]
        if open_items:
            has_data = True
            lines.append("### Open foreshadowing threads:")
            for f in open_items:
                lines.append(
                    f"- Ch.{f.get('chapter_planted', '?')}: {f.get('element', '')} "
                    f"(intended: {f.get('intended_resolution', 'unspecified')})"
                )
            lines.append("")
    except Exception as exc:
        logger.warning("Foreshadowing lookup failed: %s", exc)

    # Only add lookback instructions when there is actual data to verify against
    if has_data:
        lines.append(
            "### Lookback instructions:\n"
            "When a character asserts a fact about past events, verify it against "
            "the continuity brief above. Flag any assertion not supported by "
            "established continuity as an UNVERIFIED CLAIM."
        )

    return "\n".join(lines) if has_data else ""


def _build_retrospective_brief(project_id: str) -> str:
    """Look up the latest retrospective and format for writer context.

    Returns an empty string when there are no retrospectives or on error.
    """
    try:
        project = db.db.projects.find_one(
            {"_id": project_id},
            {"retrospectives": 1},
        ) if db.db is not None else None

        if not project:
            return ""

        result = get_latest_retrospective(project)
        if result is None:
            return ""

        return format_retrospective_for_writer(result)
    except Exception as exc:
        logger.warning("Retrospective brief lookup failed: %s", exc)
        return ""
