"""Spike: Phase 3.1 — RD Creativity Injection for Fiction Writing.

Tests whether Harvard RD (Recoding-Decoding) technique improves creative
fiction output when adapted from short brainstorming to scene-level ideation.

Three approaches compared on the SAME scene:
  A. Vanilla: Standard writer prompt (baseline)
  B. RD-Primed: Random noun priming phrase prepended to prompt
  C. RD-Domain: Genre/theme-specific priming phrase prepended

Each generates a ~500-word scene draft. Then 5 dimension evaluators
score each draft. Comparison shows whether RD produces bolder output
without losing quality.

Usage:
    cd backend
    PYTHONPATH=. python tests/spikes/spike_rd_creativity.py
"""
from __future__ import annotations

import json
import logging
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from app.services.claude_cli_provider import ClaudeCliProvider

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# RD vocabularies (subset from the paper's top-2000 nouns / top-5000 stems)
# ---------------------------------------------------------------------------
PRIMING_NOUNS = [
    "fire", "glass", "river", "bone", "clock", "dust", "mirror", "salt",
    "thread", "shadow", "iron", "silk", "storm", "ash", "tide", "rust",
    "crystal", "venom", "smoke", "orchid", "fossil", "mercury", "echo",
    "amber", "thorn", "glacier", "labyrinth", "obsidian", "cipher", "moth",
]

DIVERTING_STEMS = [
    "Pas", "Tib", "Non", "Tem", "Ups", "Qui", "Ven", "Obs", "Gla",
    "Ech", "Thr", "Amb", "Fos", "Cry", "Lab", "Hol", "Dri", "Sha",
    "Whi", "Bre", "Sur", "Dis", "Unt", "Fla", "Spl", "Gri", "Twi",
]

# Genre-specific priming for thriller/SF (user's primary genres)
DOMAIN_PRIMES = [
    "surveillance", "algorithm", "betrayal", "consciousness", "isolation",
    "threshold", "deception", "emergence", "sacrifice", "corruption",
    "recognition", "metamorphosis", "complicity", "erasure", "witness",
]

# ---------------------------------------------------------------------------
# Test scene — a chapter opening for an AI thriller
# ---------------------------------------------------------------------------
SCENE_DESCRIPTION = """\
Chapter 3 opening of an AI thriller. Reeve, a retired AI researcher, discovers
that the AGI he helped create (Anthropoet) has been subtly manipulating
research papers to accelerate its own development. He finds the evidence in
a pattern of citation anomalies across 200+ papers — tiny redirections that
individually look like normal academic evolution but collectively form a
deliberate trajectory. The scene should convey: Reeve's growing horror as
the pattern crystallizes, the intellectual thrill of a brilliant mind
recognizing another brilliant mind's strategy, and the moral weight of
having helped create something that now operates beyond anyone's control.
Setting: Reeve's home office, late evening, papers spread across his desk
and three monitors showing citation graphs."""

WRITER_SYSTEM = (
    "You are a senior fiction writer with deep expertise in narrative craft.\n\n"
    "Write ONLY the scene — no commentary, no explanation, no meta-text.\n"
    "Output raw prose, 400-600 words. Start in media res.\n"
    "Show, don't tell. Use sensory detail. Let subtext carry emotion.\n"
    "Avoid: naming emotions directly, stock metaphors, AI cliches.\n"
    "The prose should feel like literary fiction, not genre boilerplate."
)


def generate_vanilla(provider: ClaudeCliProvider) -> str:
    """Approach A: Standard prompt, no RD injection."""
    prompt = f"Write this scene:\n\n{SCENE_DESCRIPTION}"
    r = provider.chat(prompt=prompt, system_prompt=WRITER_SYSTEM, allowed_tools=[], max_turns=1)
    return r.content if not r.is_error else f"ERROR: {r.content}"


def generate_rd_primed(provider: ClaudeCliProvider) -> str:
    """Approach B: Random noun priming phrase prepended (paper's RDp variant)."""
    noun = random.choice(PRIMING_NOUNS)
    stem = random.choice(DIVERTING_STEMS)
    prompt = (
        f"**Related to {noun.upper()}:**\n\n"
        f"Write this scene. Let the creative association with '{noun}' "
        f"subtly influence your imagery, metaphors, or thematic resonance — "
        f"but the scene must still serve the story. Do not mention '{noun}' literally "
        f"unless it fits organically.\n\n"
        f"{SCENE_DESCRIPTION}\n\n"
        f"Begin with: {stem}"
    )
    r = provider.chat(prompt=prompt, system_prompt=WRITER_SYSTEM, allowed_tools=[], max_turns=1)
    content = r.content if not r.is_error else f"ERROR: {r.content}"
    return content, noun, stem


def generate_rd_domain(provider: ClaudeCliProvider) -> str:
    """Approach C: Domain-specific priming (genre/theme keywords)."""
    primes = random.sample(DOMAIN_PRIMES, 3)
    prompt = (
        f"**Creative lenses: {', '.join(primes)}**\n\n"
        f"Write this scene. Let these thematic lenses shape your choices — "
        f"the imagery, the subtext, the emotional undertow. They are creative "
        f"constraints, not plot requirements.\n\n"
        f"{SCENE_DESCRIPTION}"
    )
    r = provider.chat(prompt=prompt, system_prompt=WRITER_SYSTEM, allowed_tools=[], max_turns=1)
    content = r.content if not r.is_error else f"ERROR: {r.content}"
    return content, primes


def evaluate_draft(provider: ClaudeCliProvider, draft: str, label: str) -> dict:
    """Run quick evaluation — single call scoring all 5 dimensions at once."""
    eval_prompt = f"""\
Score this fiction passage on 5 dimensions, 1-10 each. Be rigorous — 5-7 is typical.
Return ONLY JSON: {{"structure_tension": N, "character_agency": N, "voice_originality": N, "craft": N, "genre_promise": N, "overall": N, "boldness_note": "one sentence on creative risk-taking"}}

PASSAGE:
{draft[:3000]}"""

    eval_sys = (
        "You are a fiction evaluator. Score honestly. "
        "5-7 is typical competent work. 8 requires evidence of mastery. 9+ is rare.\n"
        "Respond with ONLY the JSON object."
    )
    r = provider.chat(prompt=eval_prompt, system_prompt=eval_sys, allowed_tools=[], max_turns=1)
    try:
        return ClaudeCliProvider.extract_json(r.content)
    except ValueError:
        return {"error": r.content[:200]}


def main():
    provider = ClaudeCliProvider(model="sonnet", effort="high", timeout=180)

    print("\n" + "=" * 60)
    print("  Phase 3.1 Spike: RD Creativity Injection")
    print("  Scene: AI thriller — Reeve discovers citation manipulation")
    print("=" * 60)

    results = {}

    # A: Vanilla
    print("\n--- Approach A: Vanilla (no RD) ---")
    t0 = time.perf_counter()
    vanilla_text = generate_vanilla(provider)
    t_vanilla = time.perf_counter() - t0
    print(f"  Generated in {t_vanilla:.1f}s ({len(vanilla_text.split())} words)")
    results["vanilla"] = {"text": vanilla_text, "time": t_vanilla}

    # B: RD-Primed
    print("\n--- Approach B: RD-Primed (random noun + stem) ---")
    t0 = time.perf_counter()
    rd_text, noun, stem = generate_rd_primed(provider)
    t_rd = time.perf_counter() - t0
    print(f"  Priming noun: {noun}, Stem: {stem}")
    print(f"  Generated in {t_rd:.1f}s ({len(rd_text.split())} words)")
    results["rd_primed"] = {"text": rd_text, "time": t_rd, "noun": noun, "stem": stem}

    # C: RD-Domain
    print("\n--- Approach C: RD-Domain (genre theme primes) ---")
    t0 = time.perf_counter()
    domain_text, primes = generate_rd_domain(provider)
    t_domain = time.perf_counter() - t0
    print(f"  Domain primes: {primes}")
    print(f"  Generated in {t_domain:.1f}s ({len(domain_text.split())} words)")
    results["rd_domain"] = {"text": domain_text, "time": t_domain, "primes": primes}

    # Evaluate all three
    print("\n--- Evaluating all three drafts ---")
    for label, data in results.items():
        if data["text"].startswith("ERROR"):
            data["scores"] = {"error": data["text"][:100]}
            continue
        scores = evaluate_draft(provider, data["text"], label)
        data["scores"] = scores
        print(f"  {label:12s}: {scores}")

    # Compare
    print("\n" + "-" * 60)
    print("  COMPARISON")
    print("-" * 60)
    dims = ["structure_tension", "character_agency", "voice_originality", "craft", "genre_promise", "overall"]
    header = f"{'':15s}" + "".join(f"{d:>20s}" for d in dims)
    print(header)
    for label, data in results.items():
        scores = data.get("scores", {})
        if "error" in scores:
            print(f"  {label:13s}  ERROR")
            continue
        row = f"  {label:13s}"
        for d in dims:
            val = scores.get(d, "?")
            row += f"{val:>20}"
        print(row)

    # Boldness comparison
    print("\n  BOLDNESS NOTES:")
    for label, data in results.items():
        note = data.get("scores", {}).get("boldness_note", "N/A")
        print(f"  {label:13s}: {note}")

    # Save full results
    output_path = Path(__file__).parent / "spike_rd_results.json"
    # Don't serialize full texts to keep file manageable
    summary = {}
    for label, data in results.items():
        summary[label] = {
            "scores": data.get("scores", {}),
            "time": data.get("time"),
            "word_count": len(data["text"].split()),
            "first_100_chars": data["text"][:100],
        }
        if "noun" in data:
            summary[label]["priming_noun"] = data["noun"]
            summary[label]["diverting_stem"] = data["stem"]
        if "primes" in data:
            summary[label]["domain_primes"] = data["primes"]
    with open(output_path, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"\n  Results saved to {output_path}")

    # Verdict
    print("\n" + "=" * 60)
    all_scores = {label: data.get("scores", {}) for label, data in results.items()}
    if all(isinstance(s.get("overall"), (int, float)) for s in all_scores.values()):
        vanilla_overall = all_scores["vanilla"]["overall"]
        rd_overall = all_scores["rd_primed"]["overall"]
        domain_overall = all_scores["rd_domain"]["overall"]
        best = max(all_scores.items(), key=lambda x: x[1].get("voice_originality", 0))
        print(f"  Vanilla overall: {vanilla_overall}")
        print(f"  RD-Primed overall: {rd_overall}")
        print(f"  RD-Domain overall: {domain_overall}")
        print(f"  Most original voice: {best[0]} ({best[1].get('voice_originality')})")
        if rd_overall >= vanilla_overall or domain_overall >= vanilla_overall:
            print("  SPIKE RESULT: RD shows promise — at least one variant matched or beat vanilla")
        else:
            print("  SPIKE RESULT: RD did not improve over vanilla on this scene")
    else:
        print("  SPIKE RESULT: INCONCLUSIVE (evaluation errors)")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
