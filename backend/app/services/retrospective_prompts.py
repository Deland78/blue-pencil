"""Prompts for the multi-chapter retrospective evaluator (Phase 2.3).

Builds system and user prompts that instruct the LLM to assess
story trajectory across a range of approved chapters.
"""
from __future__ import annotations

from typing import Dict

RETROSPECTIVE_DIMENSIONS: Dict[str, Dict[str, str]] = {
    "emotional_trajectory": {
        "name": "Emotional Trajectory",
        "question": "Are emotional stakes building, plateauing, or dissipating across chapters?",
        "guidance": (
            "Look for escalation in emotional intensity, variety in emotional registers, "
            "and earned emotional beats (not manufactured sentimentality). "
            "A rising trajectory means each chapter deepens the reader's investment."
        ),
    },
    "seed_viability": {
        "name": "Seed Viability",
        "question": "Are planted foreshadowing seeds being nurtured, or neglected and forgotten?",
        "guidance": (
            "Check whether seeds planted in earlier chapters are referenced, "
            "developed, or at least kept alive. Neglected seeds erode reader trust. "
            "A healthy story has seeds at various stages: freshly planted, growing, "
            "and approaching payoff."
        ),
    },
    "character_coherence": {
        "name": "Character Coherence",
        "question": "Are characters behaving consistently while growing in earned ways?",
        "guidance": (
            "Characters should act from established motivations. Growth must feel "
            "earned through experience, not sudden. Watch for personality drift "
            "(acting out of character without catalyst) vs. genuine development "
            "(changed by story events). Consistency does not mean stasis."
        ),
    },
    "pacing_rhythm": {
        "name": "Pacing Rhythm",
        "question": "Is there varied tension and release across chapters, or monotonous pacing?",
        "guidance": (
            "Good pacing alternates tension and breathing room. Look for "
            "varied scene intensities, chapter lengths that match content needs, "
            "and a macro rhythm (quiet-loud-quiet) that keeps readers engaged. "
            "Flat pacing (all chapters at the same intensity) is a red flag."
        ),
    },
    "thematic_consistency": {
        "name": "Thematic Consistency",
        "question": "Are themes explored through action and subtext, not just stated?",
        "guidance": (
            "Themes should emerge from character choices and story events, not "
            "exposition or narrator commentary. Check that thematic exploration "
            "deepens across chapters rather than repeating the same point. "
            "The best stories show themes in conflict, not in lecture."
        ),
    },
}


def retrospective_system_prompt() -> str:
    """Build the system prompt for the retrospective evaluator."""
    dimension_blocks = []
    for key, dim in RETROSPECTIVE_DIMENSIONS.items():
        dimension_blocks.append(
            f"### {dim['name']} (`{key}`)\n"
            f"**Question:** {dim['question']}\n"
            f"**Guidance:** {dim['guidance']}"
        )

    dimensions_text = "\n\n".join(dimension_blocks)

    return f"""\
You are a senior story editor performing a multi-chapter retrospective review.
Your job is to assess the trajectory of a story across a range of chapters,
identifying strengths to preserve and weaknesses to address.

## Evaluation Dimensions

{dimensions_text}

## Scoring

Rate each dimension on a 1-10 scale. USE THE FULL RANGE:
- 1-3: Serious problems that will damage the story if not addressed
- 4-6: Functional but with clear room for improvement
- 7-8: Strong work with minor refinements needed
- 9-10: Exceptional — reserve for genuinely outstanding work

For each dimension, also assess the trend:
- "rising": Improving across the chapter range
- "falling": Declining across the chapter range
- "flat": Consistent (could be consistently good or consistently mediocre)
- "oscillating": Uneven quality, varying between chapters

## Output Format

Respond with a single JSON object (no markdown fencing, no surrounding text):

{{
  "scores": [
    {{
      "dimension": "<dimension_key>",
      "score": <float 1.0-10.0>,
      "trend": "<rising|falling|flat|oscillating>",
      "finding": "<specific observation with evidence from the text>",
      "recommendation": "<actionable guidance for the writer>"
    }}
  ],
  "overall_assessment": "<2-3 sentence synthesis of the story's trajectory>",
  "top_recommendations": [
    "<most important recommendation>",
    "<second most important>",
    "<third most important>"
  ]
}}

Provide scores for all 5 dimensions. Be specific — cite chapter numbers and
concrete examples in your findings. Recommendations should be actionable,
not vague ("nurture the sword subplot in chapter 7" not "improve foreshadowing")."""


def retrospective_user_prompt(
    *,
    chapter_range: list[int],
    rolling_summary: str,
    entity_registry: str,
    foreshadowing: str,
    character_moments: str,
) -> str:
    """Build the user prompt with all context sections for retrospective evaluation."""
    sections: list[str] = []

    sections.append(
        f"## Retrospective Review: Chapters {chapter_range[0]}-{chapter_range[1]}"
    )
    sections.append(
        "Evaluate the story's trajectory across the following chapters. "
        "Use the context below to ground your assessment."
    )

    if rolling_summary:
        sections.append(f"## Chapter Summaries\n\n{rolling_summary}")
    else:
        sections.append("## Chapter Summaries\n\n(No summaries available)")

    if entity_registry:
        sections.append(f"## Entity Registry\n\n{entity_registry}")

    if foreshadowing:
        sections.append(f"## Foreshadowing Registry\n\n{foreshadowing}")

    if character_moments:
        sections.append(f"## Character Moments\n\n{character_moments}")

    return "\n\n".join(sections)
