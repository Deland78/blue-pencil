"""One command for the simulated writers and the model comparison.

    python -m evals.run cases             # write the cases as a readable page
    python -m evals.run fake              # free rehearsal, no network
    python -m evals.run live --pilot      # one writer, one case per task: measures cost
    python -m evals.run live              # real models; stops at $25 in total

``live`` reads ANTHROPIC_API_KEY the way the app does (backend/.env). Every call
goes through a local meter that refuses anything that could pass the cap. The
tally is kept in evals/runs/spend.json, so repeat runs share the same $25.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
RUNS = HERE / "runs"
TOTAL_CAP = 25.0
SIMULATION_CAP = 8.0  # so a chatty simulation can't starve the comparison


def cases_page() -> str:
    from evals import compare_models as cm, graders, judge
    from evals.tasks import CASES, WRITERS
    out = ["# Evaluation cases and grading", "",
           "Everything here was written for this test; none of it is from your stories.", "",
           "## The ten writers", "", "| Writer | Age | Who | Story | Asks | Fix requested |", "|---" * 6 + "|"]
    out += [f"| {w['id']} | {w['age']} | {w['who']} | {w['title']} | {w['ask']} | "
            f"“{w['quote']}” → {w['fix']} |" for w in WRITERS.values()]
    how = {
        "table.categorize": "Exact label match; blank is right when nothing fits.",
        "canon.ask": "Right answer citing the right fact, or an honest “not in canon”.",
        "continuity.verify": "Flags exactly the contradicted fact, and nothing in the clean cases.",
        "canon.extraction": "Finds every expected fact and records nothing false. Expected facts are matched by pattern.",
        "review.comments": "At least one note lands on the planted flaw.",
    }
    for task, cands in cm.CANDIDATES.items():
        cases = CASES[task]
        out += ["", f"## {task} ({len(cases)} cases)", "",
                "Models: " + ", ".join(f"`{c}`" for c in cands) + ". The first is today's.", ""]
        if task in how:
            out += [f"**Graded by code.** {how[task]}", ""]
        else:
            out += ["**Graded by a blind judge**, each pair shown in both orders. " + " ".join(
                f"`{cands[0].model}` vs `{c.model}` is judged by "
                f"`{judge.judge_for(cands[0].model, c.model)}`." for c in cands[1:])
                    + f" {graders.RUBRICS[task]}", ""]
        keys = [k for k in cases[0] if k != "id"]
        out += ["| Case | " + " | ".join(keys) + " |", "|---" * (len(keys) + 1) + "|"]
        for c in cases:
            cells = [("; ".join(map(str, v)) if isinstance(v, list) else str(v)) for v in (c.get(k) for k in keys)]
            out.append(f"| {c['id']} | " + " | ".join(x.replace("|", "\\|") for x in cells) + " |")
    return "\n".join(out) + "\n"


def _check_models(key: str) -> None:
    """Free lookup: is the key good, and can it use every model in the test?"""
    import anthropic

    from evals import compare_models as cm, judge, simulate
    client = anthropic.Anthropic(api_key=key)
    names = {c.model for cands in cm.CANDIDATES.values() for c in cands}
    for name in sorted(names | {*judge.JUDGES, simulate.PERSONA_MODEL}):
        try:
            client.models.retrieve(name)
        except anthropic.APIError as exc:
            sys.exit(f"Nothing was spent. Checking {name} failed: {exc}")


def _projection(out: Path, simulation_cost: float, comparison_cost: float) -> str:
    """Full-run cost scaled up from a pilot's measured cost."""
    from evals import compare_models as cm
    from evals.tasks import CASES, WRITERS
    rows = [json.loads(x) for x in (out / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    answers = sum((r["cost_usd"] or 0) * len(CASES[r["task"]]) * cm.REPS.get(r["task"], 1)
                  for r in rows)
    # The judges also compete elsewhere, so their bill is what's left over.
    pilot_judging = comparison_cost - sum(r["cost_usd"] or 0 for r in rows)
    pairs = {t: len(cm.CANDIDATES[t]) - 1 for t in cm.graders.RUBRICS}
    judging = pilot_judging / sum(pairs.values()) * sum(n * len(CASES[t]) for t, n in pairs.items())
    sim = simulation_cost * len(WRITERS)
    return (f"## Projected cost of the full run\n\nWriters ${sim:.2f} + answers ${answers:.2f} + "
            f"judging ${judging:.2f} = **${sim + answers + judging:.2f}**, scaled up from this pilot. "
            "One case per task is a small sample, so expect it to be off by a third or so.\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("cases", "fake", "live"))
    ap.add_argument("--only", choices=("simulate", "compare"))
    ap.add_argument("--pilot", action="store_true",
                    help="one writer and one case per task, to project the full cost")
    ap.add_argument("--mongo", help="MongoDB for the simulated installs (default: the app's MONGO_URI). "
                                    "Creates and drops databases named bp_sim_*; touches no others.")
    ap.add_argument("--port", type=int, default=8899)
    args = ap.parse_args()
    if args.what == "cases":
        page = HERE.parent.parent / "docs" / "evals" / "cases.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(cases_page(), encoding="utf-8")
        print(page)
        return

    from app.core.config import settings
    live = args.what == "live"
    key = settings.ANTHROPIC_API_KEY if live else "fake-key-local-meter-only"
    if not key:
        sys.exit("No ANTHROPIC_API_KEY in backend/.env.")
    if live:
        _check_models(key)

    mongo_uri = args.mongo or settings.MONGO_URI
    if args.only != "compare":
        from pymongo import MongoClient
        from pymongo.errors import PyMongoError
        try:  # before anything is spent
            MongoClient(mongo_uri, serverSelectionTimeoutMS=3000).admin.command("ping")
        except PyMongoError:
            sys.exit("MongoDB isn't reachable. Start it, or pass --mongo.")

    from evals.meter import Budget, serve
    out = RUNS / f"{datetime.now():%Y%m%d-%H%M%S}-{args.what}"
    out.mkdir(parents=True)
    state = RUNS / "spend.json" if live else None
    budget = Budget(TOTAL_CAP if live else 1e9, state)
    already = budget.spent
    meter = serve(args.what, args.port, budget, delay=0.05, log_path=out / "meter.jsonl")
    meter_url = f"http://127.0.0.1:{args.port}"

    # This process's own calls (evals, judge, personas) take the same route.
    os.environ["ANTHROPIC_BASE_URL"] = meter_url
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    settings.AI_PROVIDER, settings.ANTHROPIC_API_KEY = "sdk", key
    settings.SDK_MAX_TOKENS = 16000  # keeps each call's worst-case reservation small
    import anthropic
    client = anthropic.Anthropic(api_key=key, base_url=meter_url, max_retries=3)

    parts = [f"# Blue Pencil evaluation, {datetime.now():%Y-%m-%d %H:%M}", ""]
    if not live:
        parts += ["> **FAKE RUN.** Canned replies. This checks the plumbing only; every score, "
                  "survey and model result below is meaningless.", ""]
    t0 = time.time()
    try:
        if args.only != "compare":
            from evals import simulate
            budget.limit = min(TOTAL_CAP, already + SIMULATION_CAP) if live else budget.limit
            simulate.run(out, client=client, mongo_uri=mongo_uri,
                         meter_url=meter_url, api_key=key, run_id=uuid.uuid4().hex[:6], live=live,
                         pilot=args.pilot)
            parts.append(simulate.report(out))
        simulated = budget.spent - already
        if args.only != "simulate":
            from evals import compare_models
            budget.limit = TOTAL_CAP if live else budget.limit
            compare_models.run(out, client, pilot=args.pilot)
            parts.append(compare_models.report(out))
            if args.pilot and not args.only:
                parts.append(_projection(out, simulated, budget.spent - already - simulated))
    finally:
        meter.shutdown()
        spend = budget.snapshot()
        parts += ["## Spend", "", f"{'Billed' if live else 'Pretend'} this run: ${budget.spent - already:.2f}. "
                  f"Calls: {spend['calls']}. Refused at the cap: {spend['refused']}."
                  + (f" Total so far: ${budget.spent:.2f} of ${TOTAL_CAP:.0f}." if live else ""), ""]
        (out / "report.md").write_text("\n".join(parts), encoding="utf-8")
        print(f"{out / 'report.md'}  ({time.time() - t0:.0f}s)")
        print(json.dumps(spend))


if __name__ == "__main__":
    main()
