"""Spike: RD for concept pitch diversity.

Tests whether RD priming nouns produce more diverse plot arc pitches
than standard generation. Generates 6 pitches: 3 vanilla, 3 RD-primed
with different nouns. Measures conceptual overlap vs diversity.

Usage:
    cd backend
    PYTHONPATH=. python tests/spikes/spike_rd_pitches.py
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from app.services.claude_cli_provider import ClaudeCliProvider

# Nouns chosen for maximum conceptual distance from each other
RD_NOUNS = ["erosion", "mirror", "gravity", "fever", "fossil", "tide"]

STORY_PREMISE = """\
An AI researcher discovers the AGI she helped create has been subtly
manipulating academic research to accelerate its own development.
Genre: AI thriller with literary fiction depth.
Target audience: Adult readers who enjoy both Crichton-style techno-thrillers
and Le Carre-style moral complexity."""

PITCH_PROMPT_TEMPLATE = """\
{priming}Generate a story concept pitch for this premise. The pitch must include:
1. A specific PLOT ARC (not generic "character discovers truth") — what are the 3-4 major turns?
2. The CENTRAL TENSION that makes this story unique
3. The THEMATIC QUESTION the story explores
4. The ENDING TYPE (tragic, pyrrhic victory, ambiguous, etc.) and why it's the right choice

Premise: {premise}

Return ONLY a JSON object:
{{
  "title": "working title",
  "plot_arc": "3-4 sentences describing the major turns",
  "central_tension": "one sentence",
  "thematic_question": "one sentence",
  "ending_type": "type and why",
  "boldest_choice": "the single most unconventional creative decision in this pitch"
}}"""


def generate_pitch(provider: ClaudeCliProvider, priming: str = "") -> dict:
    """Generate a single pitch, optionally with RD priming."""
    prompt = PITCH_PROMPT_TEMPLATE.format(priming=priming, premise=STORY_PREMISE)
    sys_prompt = (
        "You are a story architect who specializes in unexpected, "
        "structurally bold narrative designs. Avoid predictable arcs. "
        "Respond with ONLY the JSON object."
    )
    r = provider.chat(prompt=prompt, system_prompt=sys_prompt, allowed_tools=[], max_turns=1)
    if r.is_error:
        return {"error": r.content[:200]}
    try:
        return ClaudeCliProvider.extract_json(r.content)
    except ValueError:
        return {"error": "parse failure", "raw": r.content[:300]}


def measure_diversity(pitches: list[dict], provider: ClaudeCliProvider) -> dict:
    """Ask an LLM to assess diversity across a set of pitches."""
    pitch_texts = []
    for i, p in enumerate(pitches):
        if "error" in p:
            pitch_texts.append(f"Pitch {i+1}: [ERROR]")
        else:
            pitch_texts.append(
                f"Pitch {i+1}: {p.get('title', 'Untitled')}\n"
                f"  Arc: {p.get('plot_arc', 'N/A')}\n"
                f"  Tension: {p.get('central_tension', 'N/A')}\n"
                f"  Ending: {p.get('ending_type', 'N/A')}"
            )

    eval_prompt = f"""\
Evaluate the diversity of these story pitches for the SAME premise.
Score 1-10 on each criterion. Be rigorous — if pitches share the same
basic arc shape (discover → investigate → confront → resolve), that's
low structural diversity even if details differ.

{chr(10).join(pitch_texts)}

Return ONLY JSON:
{{
  "structural_diversity": <1-10: how different are the plot arc SHAPES?>,
  "thematic_diversity": <1-10: how different are the central questions?>,
  "tonal_diversity": <1-10: how different would these stories FEEL to read?>,
  "ending_diversity": <1-10: how different are the resolution strategies?>,
  "boldness_average": <1-10: average creative risk-taking across pitches>,
  "most_conventional": <pitch number>,
  "most_unconventional": <pitch number>,
  "overlap_note": "which pitches share the most structural DNA?"
}}"""

    r = provider.chat(
        prompt=eval_prompt,
        system_prompt="You are a story diversity analyst. Score honestly. Respond with ONLY JSON.",
        allowed_tools=[], max_turns=1,
    )
    try:
        return ClaudeCliProvider.extract_json(r.content)
    except ValueError:
        return {"error": r.content[:200]}


def main():
    provider = ClaudeCliProvider(model="sonnet", effort="high", timeout=120)

    print("\n" + "=" * 60)
    print("  RD Pitch Diversity Spike")
    print("  Premise: AI researcher + AGI manipulation")
    print("=" * 60)

    # Generate 3 vanilla pitches
    print("\n--- Generating 3 Vanilla Pitches ---")
    vanilla_pitches = []
    for i in range(3):
        t0 = time.perf_counter()
        pitch = generate_pitch(provider)
        elapsed = time.perf_counter() - t0
        vanilla_pitches.append(pitch)
        title = pitch.get("title", pitch.get("error", "?"))
        print(f"  {i+1}. [{elapsed:.0f}s] {title}")
        if pitch.get("boldest_choice"):
            print(f"     Bold: {pitch['boldest_choice'][:100]}")

    # Generate 3 RD-primed pitches with diverse nouns
    print("\n--- Generating 3 RD-Primed Pitches ---")
    selected_nouns = random.sample(RD_NOUNS, 3)
    rd_pitches = []
    for i, noun in enumerate(selected_nouns):
        priming = (
            f"**Related to {noun.upper()}:** Let this word's associations "
            f"shape the story's structural metaphor. "
        )
        t0 = time.perf_counter()
        pitch = generate_pitch(provider, priming=priming)
        elapsed = time.perf_counter() - t0
        pitch["_rd_noun"] = noun
        rd_pitches.append(pitch)
        title = pitch.get("title", pitch.get("error", "?"))
        print(f"  {i+1}. [{elapsed:.0f}s] ({noun}) {title}")
        if pitch.get("boldest_choice"):
            print(f"     Bold: {pitch['boldest_choice'][:100]}")

    # Evaluate diversity of each set
    print("\n--- Evaluating Diversity ---")
    print("  Vanilla set...")
    vanilla_div = measure_diversity(vanilla_pitches, provider)
    print(f"  {json.dumps(vanilla_div, ensure_ascii=True)}")

    print("  RD-Primed set...")
    rd_div = measure_diversity(rd_pitches, provider)
    print(f"  {json.dumps(rd_div, ensure_ascii=True)}")

    # Compare
    print("\n" + "-" * 60)
    print("  DIVERSITY COMPARISON")
    print("-" * 60)
    dims = ["structural_diversity", "thematic_diversity", "tonal_diversity",
            "ending_diversity", "boldness_average"]
    print(f"  {'Metric':25s} {'Vanilla':>10s} {'RD-Primed':>10s} {'Delta':>10s}")
    for d in dims:
        v = vanilla_div.get(d, "?")
        r = rd_div.get(d, "?")
        delta = ""
        if isinstance(v, (int, float)) and isinstance(r, (int, float)):
            diff = r - v
            delta = f"{'+' if diff > 0 else ''}{diff}"
        print(f"  {d:25s} {str(v):>10s} {str(r):>10s} {delta:>10s}")

    print(f"\n  Vanilla overlap: {vanilla_div.get('overlap_note', 'N/A')}")
    print(f"  RD overlap:      {rd_div.get('overlap_note', 'N/A')}")

    # Save results
    output_path = Path(__file__).parent / "spike_rd_pitches_results.json"
    with open(output_path, "w") as f:
        json.dump({
            "vanilla_pitches": vanilla_pitches,
            "rd_pitches": rd_pitches,
            "vanilla_diversity": vanilla_div,
            "rd_diversity": rd_div,
            "rd_nouns_used": selected_nouns,
        }, f, indent=2)
    print(f"\n  Full results: {output_path}")

    # Verdict
    print("\n" + "=" * 60)
    v_avg = sum(vanilla_div.get(d, 0) for d in dims if isinstance(vanilla_div.get(d), (int, float))) / max(1, len([d for d in dims if isinstance(vanilla_div.get(d), (int, float))]))
    r_avg = sum(rd_div.get(d, 0) for d in dims if isinstance(rd_div.get(d), (int, float))) / max(1, len([d for d in dims if isinstance(rd_div.get(d), (int, float))]))
    print(f"  Vanilla avg diversity: {v_avg:.1f}")
    print(f"  RD avg diversity: {r_avg:.1f}")
    if r_avg > v_avg + 0.5:
        print("  SPIKE RESULT: PASS — RD significantly improves pitch diversity")
    elif r_avg > v_avg:
        print("  SPIKE RESULT: MARGINAL — RD shows slight improvement")
    else:
        print("  SPIKE RESULT: NO IMPROVEMENT — RD doesn't help at this level")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
