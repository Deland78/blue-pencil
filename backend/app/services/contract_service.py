"""Chapter Contract generation and formatting service.

Generates chapter contracts from approved outlines and formats them
for injection into writer and evaluator prompts.
"""
from __future__ import annotations

import logging
from typing import Dict, Optional

from app.models.chapter_contract import ChapterContract
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.provider_factory import get_provider
from app.services.memory_service import memory_service
from app.services.prompts import contract_generation_prompt

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Dimension -> contract section mapping for evaluator formatting
# ---------------------------------------------------------------------------

_DIMENSION_SECTIONS: Dict[str, list[str]] = {
    "structure_tension": ["plot_threads", "narrative_function", "foreshadowing_seeds"],
    "character_agency": ["emotional_beats", "plot_threads"],
    "voice_originality": ["emotional_beats", "foreshadowing_seeds"],
    "craft": ["emotional_beats", "narrative_function"],
    "genre_promise": ["narrative_function", "plot_threads", "foreshadowing_seeds"],
    # Resonance (UAT #12) is the earned revelation / narrative payoff — evaluate it
    # against the chapter's emotional beats and its narrative function.
    "resonance": ["emotional_beats", "narrative_function"],
}


# ---------------------------------------------------------------------------
# Contract generation
# ---------------------------------------------------------------------------

def generate_chapter_contract(
    *,
    project_id: str,
    outline_content: str,
    chapter_number: int,
    genre: str,
) -> Optional[dict]:
    """Generate a chapter contract from an approved outline.

    Makes a single CLI call (Sonnet) with the contract generation prompt,
    validates through the ChapterContract model, and returns model_dump().
    Returns None on error (non-blocking).
    """
    try:
        # Build continuity brief from memory service registries
        continuity_parts: list[str] = []
        try:
            entities = memory_service.get_entity_registry(project_id)
            if entities:
                entity_lines = []
                for ent in entities:
                    name = ent.get("entity_name", "Unknown")
                    desc = ent.get("description", ent.get("role", ""))
                    entity_lines.append(f"- {name}: {desc}")
                continuity_parts.append(
                    "ENTITIES:\n" + "\n".join(entity_lines)
                )

            foreshadowing = memory_service.get_foreshadowing_registry(project_id)
            if foreshadowing:
                fs_lines = []
                for fs in foreshadowing:
                    element = fs.get("element", "Unknown")
                    resolution = fs.get("intended_resolution", "")
                    status = fs.get("status", "open")
                    fs_lines.append(f"- {element} ({status}): {resolution}")
                continuity_parts.append(
                    "OPEN FORESHADOWING:\n" + "\n".join(fs_lines)
                )
        except Exception as exc:
            logger.warning("Failed to build continuity brief: %s", exc)

        continuity_brief = "\n\n".join(continuity_parts)

        prompt = contract_generation_prompt(
            outline_content=outline_content,
            chapter_number=chapter_number,
            continuity_brief=continuity_brief,
        )

        provider = get_provider(model="sonnet", effort="high", timeout=120)
        response = provider.chat(
            prompt=prompt,
            allowed_tools=[],
            max_turns=1,
            workflow="contract.generate",
        )

        if response.is_error:
            logger.warning(
                "Contract generation CLI error for chapter %d: %s",
                chapter_number, response.content[:200],
            )
            return None

        data = ClaudeCliProvider.extract_json(response.content)
        contract = ChapterContract(**data)
        logger.info(
            "Generated contract for chapter %d: %d beats, %d threads, %d seeds",
            chapter_number,
            len(contract.emotional_beats),
            len(contract.plot_threads),
            len(contract.foreshadowing_seeds),
        )
        return contract.model_dump()

    except Exception as exc:
        logger.warning(
            "Contract generation failed for chapter %d (non-blocking): %s",
            chapter_number, exc,
        )
        return None


# ---------------------------------------------------------------------------
# Format for writer prompt
# ---------------------------------------------------------------------------

def format_contract_for_writer(contract: Optional[dict]) -> str:
    """Format a contract as markdown sections for injection into the writer prompt.

    Returns "" if contract is None.
    """
    if not contract:
        return ""

    parts: list[str] = ["=== CHAPTER CONTRACT ==="]
    parts.append(
        "The following contract defines specific success criteria for this chapter. "
        "Your draft MUST satisfy these criteria.\n"
    )

    # Emotional beats
    beats = contract.get("emotional_beats", [])
    if beats:
        parts.append("## Emotional Beats")
        for beat in beats:
            char = f" ({beat['character']})" if beat.get("character") else ""
            parts.append(f"- [{beat.get('intensity', 'medium').upper()}]{char} {beat['description']}")
        parts.append("")

    # Plot threads
    threads = contract.get("plot_threads", [])
    if threads:
        parts.append("## Plot Threads")
        for thread in threads:
            parts.append(
                f"- [{thread.get('status', 'advance').upper()}] "
                f"{thread['thread_name']}: {thread['advancement']}"
            )
        parts.append("")

    # Foreshadowing seeds
    seeds = contract.get("foreshadowing_seeds", [])
    if seeds:
        parts.append("## Foreshadowing Seeds")
        for seed in seeds:
            parts.append(
                f"- [{seed.get('subtlety', 'embedded').upper()}] "
                f"{seed['element']} (payoff: {seed['payoff_hint']})"
            )
        parts.append("")

    # Narrative function
    nf = contract.get("narrative_function")
    if nf:
        parts.append("## Narrative Function")
        parts.append(f"- Role: {nf.get('role', 'N/A')}")
        parts.append(f"- Arc Position: {nf.get('arc_position', 'N/A')}")
        parts.append(f"- Chapter Promise: {nf.get('chapter_promise', 'N/A')}")
        parts.append("")

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Format for evaluator prompt (dimension-specific)
# ---------------------------------------------------------------------------

def format_contract_for_evaluator(
    contract: Optional[dict],
    dimension: str,
) -> str:
    """Format only contract sections relevant to the given evaluation dimension.

    Returns "" if contract is None or the dimension has no mapping.
    """
    if not contract:
        return ""

    sections = _DIMENSION_SECTIONS.get(dimension, [])
    if not sections:
        return ""

    parts: list[str] = [
        "=== CONTRACT CRITERIA ===",
        f"Evaluate this chapter against the following contract elements "
        f"(dimension: {dimension.replace('_', ' ').title()}):\n",
    ]

    if "emotional_beats" in sections:
        beats = contract.get("emotional_beats", [])
        if beats:
            parts.append("## Emotional Beats")
            for beat in beats:
                char = f" ({beat['character']})" if beat.get("character") else ""
                parts.append(f"- [{beat.get('intensity', 'medium').upper()}]{char} {beat['description']}")
            parts.append("")

    if "plot_threads" in sections:
        threads = contract.get("plot_threads", [])
        if threads:
            parts.append("## Plot Threads")
            for thread in threads:
                parts.append(
                    f"- [{thread.get('status', 'advance').upper()}] "
                    f"{thread['thread_name']}: {thread['advancement']}"
                )
            parts.append("")

    if "foreshadowing_seeds" in sections:
        seeds = contract.get("foreshadowing_seeds", [])
        if seeds:
            parts.append("## Foreshadowing Seeds")
            for seed in seeds:
                parts.append(
                    f"- [{seed.get('subtlety', 'embedded').upper()}] "
                    f"{seed['element']} (payoff: {seed['payoff_hint']})"
                )
            parts.append("")

    if "narrative_function" in sections:
        nf = contract.get("narrative_function")
        if nf:
            parts.append("## Narrative Function")
            parts.append(f"- Role: {nf.get('role', 'N/A')}")
            parts.append(f"- Arc Position: {nf.get('arc_position', 'N/A')}")
            parts.append(f"- Chapter Promise: {nf.get('chapter_promise', 'N/A')}")
            parts.append("")

    # If only the header was added, no relevant sections exist
    if len(parts) <= 2:
        return ""

    return "\n".join(parts)
