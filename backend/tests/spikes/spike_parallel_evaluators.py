"""Spike: Phase 2.1 — Parallel dimension-focused evaluator calls.

Validates:
  1. Can we spawn 5 concurrent `claude` CLI processes (one per dimension)?
  2. Does each return structured JSON with dimension score + issues?
  3. What is wall-clock time for parallel vs sequential?
  4. Total token cost for a 5-dimension review?
  5. Windows stability with concurrent subprocesses?

Usage:
    cd backend
    python tests/spike_parallel_evaluators.py

Pass --sequential to run dimensions one at a time for comparison.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

# Add backend to path so we can import the provider
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services.claude_cli_provider import ClaudeCliProvider

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Test passage — ~300 words, enough for meaningful eval, cheap enough for spike
# ---------------------------------------------------------------------------
TEST_PASSAGE = """\
The station corridor was empty at three in the morning, the fluorescent
lights humming a frequency that made Sarah's fillings ache. She walked
faster. Behind her, the footsteps matched her pace — not hurrying, not
falling behind. Just keeping the same distance she'd noticed at the
ticket machine.

She stopped at the platform edge and turned. The man was young, maybe
twenty-five, in a grey coat that hung off him like it belonged to
someone larger. He stopped too. Looked at the arrivals board as though
he had somewhere to be at three in the morning.

"The next train isn't for forty minutes," she said. Her voice echoed
off the tile walls.

He smiled. Not a threatening smile — worse, a practised one. "I know.
I like the quiet."

Sarah's hand found her phone in her jacket pocket. Her thumb was on
the emergency dial before she remembered: no signal down here. The
station had killed its repeater to save money. She'd read about it in
the local paper, had meant to write a letter of complaint. Funny, the
things that seem urgent after midnight.

"I'm Marcus," he said, and extended a hand as though they were at a
dinner party. "You don't have to shake it. I understand how this
looks."

She didn't shake it. Instead she sat on the bench, keeping two arm-
lengths between them, and watched the empty track. If she ran, he'd
know she was afraid. If she stayed, she'd know in forty minutes
whether she had reason to be.

The fluorescent light above Marcus flickered. In the strobe-flash
dark she saw him reach into his coat, and every nerve in her body told
her she'd waited too long.

He pulled out a book. Dog-eared, spine cracked. He began to read.
"""

# ---------------------------------------------------------------------------
# Dimension definitions (from design spec)
# ---------------------------------------------------------------------------
DIMENSIONS = {
    "structure_tension": {
        "name": "Structure & Tension",
        "focus": (
            "Scene turns (McKee value shifts), pacing, stakes escalation, "
            "causal logic. Does the scene have a clear value shift from "
            "beginning to end? Does tension build through reversals?"
        ),
    },
    "character_agency": {
        "name": "Character & Agency",
        "focus": (
            "Costly choices driving action, earned motivations, emotional "
            "proportionality. Do characters make decisions that cost them "
            "something? Are reactions proportional to stimuli?"
        ),
    },
    "voice_originality": {
        "name": "Voice & Originality",
        "focus": (
            "Distinctive prose, fresh imagery, anti-generic language, "
            "character-specific dialogue. Does the writing avoid clichés? "
            "Is there a recognizable voice?"
        ),
    },
    "craft": {
        "name": "Craft",
        "focus": (
            "Show-don't-tell, dialogue subtext, sensory detail, prose "
            "rhythm, active verbs. Is information conveyed through action "
            "and imagery rather than exposition?"
        ),
    },
    "genre_promise": {
        "name": "Genre Promise",
        "focus": (
            "Genre-specific conventions fulfilled. For thriller/suspense: "
            "escalating threat, ticking clock, atmosphere of danger, "
            "reader kept off-balance."
        ),
    },
}


def build_evaluator_prompt(dimension_key: str, dim: dict) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for a single dimension evaluator."""

    system_prompt = f"""\
You are an expert fiction evaluator specializing in the dimension: {dim['name']}.

Your evaluation focus:
{dim['focus']}

You MUST respond with ONLY a JSON object — no prose, no markdown fences, no explanation.
The JSON schema:
{{
  "dimension": "{dimension_key}",
  "score": <float 1-10>,
  "issues": [
    {{
      "description": "<what's wrong>",
      "severity": "<minor|moderate|major>",
      "line_hint": "<quote a few words from the passage near the issue>"
    }}
  ],
  "strengths": ["<what works well>"],
  "summary": "<1-2 sentence overall assessment>"
}}
"""

    user_prompt = f"""\
Evaluate this passage on the dimension "{dim['name']}".

PASSAGE:
{TEST_PASSAGE}

Respond with ONLY the JSON object described in your instructions.
"""
    return system_prompt, user_prompt


def run_single_evaluator(
    dimension_key: str,
    dim: dict,
    provider: ClaudeCliProvider,
) -> dict[str, Any]:
    """Run one evaluator call. Returns result dict with timing."""
    system_prompt, user_prompt = build_evaluator_prompt(dimension_key, dim)

    t0 = time.perf_counter()
    response = provider.chat(
        prompt=user_prompt,
        system_prompt=system_prompt,
        allowed_tools=[],
        max_turns=1,
    )
    elapsed_s = time.perf_counter() - t0

    result = {
        "dimension": dimension_key,
        "elapsed_s": round(elapsed_s, 1),
        "is_error": response.is_error,
        "input_tokens": response.input_tokens,
        "output_tokens": response.output_tokens,
        "cost_usd": response.total_cost_usd,
    }

    if response.is_error:
        result["error"] = response.content[:500]
        return result

    try:
        parsed = provider.extract_json(response.content)
        result["score"] = parsed.get("score")
        result["issues"] = parsed.get("issues", [])
        result["strengths"] = parsed.get("strengths", [])
        result["summary"] = parsed.get("summary", "")
    except ValueError as e:
        result["parse_error"] = str(e)
        result["raw_content"] = response.content[:500]

    return result


def run_parallel(provider: ClaudeCliProvider) -> list[dict]:
    """Spawn all 5 evaluators concurrently."""
    results = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {
            pool.submit(run_single_evaluator, key, dim, provider): key
            for key, dim in DIMENSIONS.items()
        }
        for future in as_completed(futures):
            dim_key = futures[future]
            try:
                results.append(future.result())
            except Exception as e:
                results.append({"dimension": dim_key, "is_error": True, "error": str(e)})
    return results


def run_sequential(provider: ClaudeCliProvider) -> list[dict]:
    """Run all 5 evaluators one at a time."""
    results = []
    for key, dim in DIMENSIONS.items():
        results.append(run_single_evaluator(key, dim, provider))
    return results


def merge_results(results: list[dict]) -> dict:
    """Merge 5 dimension results into a single review summary."""
    scores = {}
    all_issues = []
    all_strengths = []
    total_tokens_in = 0
    total_tokens_out = 0
    total_cost = 0.0

    for r in results:
        dim = r["dimension"]
        if r.get("is_error"):
            scores[dim] = None
        else:
            scores[dim] = r.get("score")
            all_issues.extend(
                {**issue, "dimension": dim}
                for issue in r.get("issues", [])
            )
            all_strengths.extend(
                {"dimension": dim, "strength": s}
                for s in r.get("strengths", [])
            )
        total_tokens_in += r.get("input_tokens", 0)
        total_tokens_out += r.get("output_tokens", 0)
        total_cost += r.get("cost_usd", 0.0)

    valid_scores = [s for s in scores.values() if s is not None]
    avg_score = sum(valid_scores) / len(valid_scores) if valid_scores else 0.0

    return {
        "dimension_scores": scores,
        "average_score": round(avg_score, 1),
        "issues": all_issues,
        "strengths": all_strengths,
        "total_input_tokens": total_tokens_in,
        "total_output_tokens": total_tokens_out,
        "total_cost_usd": round(total_cost, 4),
    }


def main():
    parser = argparse.ArgumentParser(description="Phase 2.1 spike: parallel evaluators")
    parser.add_argument("--sequential", action="store_true", help="Run sequentially for comparison")
    parser.add_argument("--model", default="sonnet", help="Model to use (default: sonnet for cost)")
    parser.add_argument("--effort", default="medium", help="Effort level (default: medium)")
    args = parser.parse_args()

    provider = ClaudeCliProvider(
        model=args.model,
        effort=args.effort,
        timeout=120,  # 2 min per call should be plenty for short passage
    )

    mode = "SEQUENTIAL" if args.sequential else "PARALLEL"
    print(f"\n{'='*60}")
    print(f"  Phase 2.1 Spike: {mode} 5-Dimension Evaluation")
    print(f"  Model: {args.model} | Effort: {args.effort}")
    print("  Passage: ~300 words (thriller/suspense)")
    print(f"{'='*60}\n")

    t0 = time.perf_counter()
    if args.sequential:
        results = run_sequential(provider)
    else:
        results = run_parallel(provider)
    total_elapsed = time.perf_counter() - t0

    # Print individual dimension results
    for r in sorted(results, key=lambda x: x["dimension"]):
        dim = r["dimension"]
        status = "ERROR" if r.get("is_error") else f"score={r.get('score', '?')}"
        elapsed = r.get("elapsed_s", "?")
        tokens = f"in={r.get('input_tokens', 0)} out={r.get('output_tokens', 0)}"
        print(f"  {DIMENSIONS[dim]['name']:25s}  {status:12s}  {elapsed:>6}s  {tokens}")
        if r.get("parse_error"):
            print(f"    PARSE ERROR: {r['parse_error']}")
        if r.get("error"):
            print(f"    ERROR: {r['error'][:200]}")

    # Print merged summary
    merged = merge_results(results)
    print(f"\n{'-'*60}")
    print("  MERGED REVIEW")
    print(f"  Average score: {merged['average_score']}/10")
    print(f"  Issues found: {len(merged['issues'])}")
    print(f"  Strengths found: {len(merged['strengths'])}")
    print(f"  Total tokens: {merged['total_input_tokens']} in / {merged['total_output_tokens']} out")
    print(f"  Total cost: ${merged['total_cost_usd']}")
    print(f"  Wall-clock time: {total_elapsed:.1f}s ({mode})")
    print(f"{'-'*60}\n")

    # Print issues for inspection
    if merged["issues"]:
        print("  ISSUES:")
        for issue in merged["issues"]:
            dim_name = DIMENSIONS[issue["dimension"]]["name"]
            print(f"    [{dim_name}] ({issue.get('severity', '?')}) {issue.get('description', '?')}")
        print()

    # Write full results to JSON for analysis
    output_path = Path(__file__).parent / "spike_parallel_results.json"
    with open(output_path, "w") as f:
        json.dump(
            {
                "mode": mode.lower(),
                "model": args.model,
                "effort": args.effort,
                "wall_clock_s": round(total_elapsed, 1),
                "merged": merged,
                "dimension_results": results,
            },
            f,
            indent=2,
        )
    print(f"  Full results written to {output_path}")

    # Spike verdict
    print(f"\n{'='*60}")
    errors = [r for r in results if r.get("is_error") or r.get("parse_error")]
    if not errors:
        print("  SPIKE RESULT: PASS")
        print(f"  All 5 dimensions returned valid JSON scores ({mode})")
    else:
        print(f"  SPIKE RESULT: PARTIAL ({len(errors)} dimension(s) failed)")
        for e in errors:
            print(f"    - {e['dimension']}: {e.get('error', e.get('parse_error', '?'))[:100]}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
