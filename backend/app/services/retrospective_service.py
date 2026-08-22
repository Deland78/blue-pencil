"""Multi-chapter retrospective service (Phase 2.3).

Periodically evaluates story trajectory across approved chapters,
assessing emotional arc, seed viability, character coherence,
pacing rhythm, and thematic consistency.

Results are stored on the project and injected into future writer context.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.models.retrospective import RetrospectiveResult, TrajectoryScore
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.provider_factory import get_provider
from app.services.memory_service import memory_service
from app.services.retrospective_prompts import (
    retrospective_system_prompt,
    retrospective_user_prompt,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Trigger logic
# ---------------------------------------------------------------------------

def should_run_retrospective(approved_count: int, interval: int = 3) -> bool:
    """Return True when it's time for a retrospective evaluation.

    Triggers every ``interval`` approved chapters (e.g., at 3, 6, 9, ...).
    """
    return approved_count > 0 and approved_count % interval == 0


# ---------------------------------------------------------------------------
# Context formatting helpers
# ---------------------------------------------------------------------------

def _format_entities(entities: List[Dict[str, Any]]) -> str:
    """Format entity registry as text for the retrospective prompt."""
    if not entities:
        return ""
    lines = []
    for ent in entities:
        name = ent.get("entity_name", "Unknown")
        fields = {
            k: v for k, v in ent.items()
            if k not in ("_id", "project_id", "entity_name", "updated_at")
        }
        if fields:
            field_str = ", ".join(f"{k}: {v}" for k, v in fields.items())
            lines.append(f"- {name}: {field_str}")
        else:
            lines.append(f"- {name}")
    return "\n".join(lines)


def _format_foreshadowing(items: List[Dict[str, Any]]) -> str:
    """Format foreshadowing registry as text for the retrospective prompt."""
    if not items:
        return ""
    lines = []
    for f in items:
        element = f.get("element", "Unknown")
        ch = f.get("chapter_planted", "?")
        resolution = f.get("intended_resolution", "unspecified")
        status = f.get("status", "open")
        lines.append(f"- {element} (planted ch {ch}, {status}): {resolution}")
    return "\n".join(lines)


def _format_character_moments(moments: List[Dict[str, Any]]) -> str:
    """Format character moments as text for the retrospective prompt."""
    if not moments:
        return ""
    lines = []
    for m in moments:
        character = m.get("character", "Unknown")
        chapter = m.get("chapter", "?")
        moment_type = m.get("moment_type", "moment")
        description = m.get("description", "")
        lines.append(f"- Ch {chapter}: {character} — {description} ({moment_type})")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main retrospective evaluation
# ---------------------------------------------------------------------------

def run_retrospective(
    *,
    project_id: str,
    chapter_range: list[int],
) -> Optional[RetrospectiveResult]:
    """Run a multi-chapter retrospective evaluation.

    Assembles context from memory service registries, calls Opus CLI,
    and parses the structured JSON response into a RetrospectiveResult.

    Returns None on any error (non-blocking by design).
    """
    try:
        # 1. Assemble context
        rolling_summary = memory_service.get_rolling_summary(
            project_id, current_chapter=chapter_range[1]
        )
        entities = memory_service.get_entity_registry(project_id)
        foreshadowing = memory_service.get_foreshadowing_registry(project_id)
        character_moments = memory_service.get_character_moments(
            project_id, chapter_min=chapter_range[0], chapter_max=chapter_range[1]
        )

        # 2. Format context as text
        entity_text = _format_entities(entities)
        foreshadowing_text = _format_foreshadowing(foreshadowing)
        moments_text = _format_character_moments(character_moments)

        # 3. Build prompts
        system_prompt = retrospective_system_prompt()
        user_prompt = retrospective_user_prompt(
            chapter_range=chapter_range,
            rolling_summary=rolling_summary,
            entity_registry=entity_text,
            foreshadowing=foreshadowing_text,
            character_moments=moments_text,
        )

        # 4. Single Opus CLI call
        provider = get_provider(model="opus", effort="high")
        response = provider.chat(
            prompt=user_prompt,
            system_prompt=system_prompt,
            allowed_tools=[],
            max_turns=1,
            workflow="retrospective",
        )

        if response.is_error:
            logger.warning(
                "Retrospective CLI error for chapters %s: %s",
                chapter_range, response.content[:200],
            )
            return None

        # 5. Parse JSON response
        data = ClaudeCliProvider.extract_json(response.content)

        scores = []
        for s in data.get("scores", []):
            try:
                scores.append(TrajectoryScore(**s))
            except Exception as score_exc:
                logger.warning("Skipping invalid trajectory score: %s", score_exc)

        result = RetrospectiveResult(
            chapter_range=chapter_range,
            scores=scores,
            overall_assessment=data.get("overall_assessment", ""),
            top_recommendations=data.get("top_recommendations", []),
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            # cost_for_totals(): a None cost (unpriced model) must not fail the
            # float field's validation — that silently discarded the PAID result
            # via the broad except below (GW3 P0 review fix A).
            cost_usd=response.cost_for_totals(),
        )

        logger.info(
            "Retrospective complete for chapters %s: avg_score=%.1f, cost=$%.4f",
            chapter_range, result.average_score, result.cost_usd,
        )
        return result

    except Exception as exc:
        logger.warning(
            "Retrospective failed for project %s chapters %s (non-blocking): %s",
            project_id, chapter_range, exc,
        )
        return None


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------

def get_latest_retrospective(project: dict) -> Optional[RetrospectiveResult]:
    """Get the most recent retrospective from a project document.

    Returns None if no retrospectives exist or data is invalid.
    """
    retrospectives = project.get("retrospectives", [])
    if not retrospectives:
        return None
    try:
        return RetrospectiveResult(**retrospectives[-1])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Writer context formatting
# ---------------------------------------------------------------------------

_PRIORITY_THRESHOLD = 7.0


def format_retrospective_for_writer(
    result: Optional[RetrospectiveResult],
) -> str:
    """Format retrospective findings for injection into writer context.

    Emphasizes dimensions scoring below the priority threshold (< 7.0)
    so the writer knows what to focus on improving.

    Returns "" for None input.
    """
    if result is None:
        return ""

    lines = [
        "## ARC RETROSPECTIVE (Chapters {}-{})".format(
            result.chapter_range[0], result.chapter_range[1]
        ),
        "",
    ]

    # Separate priority (below threshold) and healthy dimensions
    priority_scores = [s for s in result.scores if s.score < _PRIORITY_THRESHOLD]
    healthy_scores = [s for s in result.scores if s.score >= _PRIORITY_THRESHOLD]

    if priority_scores:
        lines.append("### PRIORITY AREAS (address in upcoming chapters):")
        for s in priority_scores:
            lines.append(
                f"- **{s.dimension}** [{s.score}/10, {s.trend}]: "
                f"{s.finding} -> {s.recommendation}"
            )
        lines.append("")

    if healthy_scores:
        lines.append("### Strengths (maintain):")
        for s in healthy_scores:
            lines.append(
                f"- **{s.dimension}** [{s.score}/10, {s.trend}]: {s.finding}"
            )
        lines.append("")

    if result.top_recommendations:
        lines.append("### Top Recommendations:")
        for rec in result.top_recommendations:
            lines.append(f"- {rec}")
        lines.append("")

    if result.overall_assessment:
        lines.append(f"Overall: {result.overall_assessment}")

    return "\n".join(lines)
