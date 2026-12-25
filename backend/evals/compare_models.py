"""Run every case against every candidate model, grade, and judge."""
from __future__ import annotations

import json
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evals import graders, judge, tasks
from evals.tasks import Candidate as C

# First entry = what the app uses today.
SMALL = [C("claude-haiku-4-5", None), C("claude-haiku-5-5", "low"), C("claude-sonnet-5-6", "low")]
PROSE = [C("claude-opus-4-8", "high"), C("claude-opus-5-6", "medium"), C("claude-sonnet-5-6", "medium")]
CANDIDATES = {
    "table.categorize": SMALL,
    "canon.ask": SMALL,
    "continuity.verify": [C("claude-haiku-4-5", None), C("claude-haiku-5-5", "medium"),
                          C("claude-sonnet-5-6", "medium")],
    "canon.extraction": [C("claude-sonnet-5", "high"), C("claude-sonnet-5-6", "medium"),
                         C("claude-haiku-5-5", "medium")],
    "review.comments": [C("claude-sonnet-5", "high"), C("claude-sonnet-5-6", "medium"),
                        C("claude-opus-5-6", "medium")],
    "table.proposal": PROSE, "table.editor": PROSE,
    "table.writer": PROSE, "review.letter": PROSE,
}
# Cheap code-graded tasks repeat, so one lucky answer counts for less.
REPS = {"table.categorize": 3, "canon.ask": 3, "continuity.verify": 3,
        "canon.extraction": 2, "review.comments": 2}


# Failures that say nothing about the model: our cap, or the service being busy.
_NOT_THE_MODEL = re.compile(
    r"run budget reached|rate.?limit|overloaded|\b(429|500|502|503|529)\b|connection|timed? ?out", re.I)


def run(out_dir: Path, client, *, workers: int = 5, pilot: bool = False) -> list:
    tasks.install()
    cases = {t: c[:1] if pilot else c for t, c in tasks.CASES.items()}
    jobs = [(task, case, cand, rep)
            for task, cands in CANDIDATES.items() for case in cases[task]
            for rep in range(1 if pilot else REPS.get(task, 1)) for cand in cands]

    def one(job):
        task, case, cand, rep = job
        row = {**tasks.run_case(task, case, cand), "rep": rep}
        row["not_run"] = bool(row["error"] and _NOT_THE_MODEL.search(
            " ".join([row["error"], *row["call_errors"]])))
        if task in graders.GRADERS:
            row["grade"] = ({"pass": False} if row["error"]
                            else graders.GRADERS[task](case, row["output"]))
        return row

    with ThreadPoolExecutor(workers) as pool, (out_dir / "results.jsonl").open("w", encoding="utf-8") as fh:
        rows = []
        for row in pool.map(one, jobs):
            rows.append(row)
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    _judge_all(rows, cases, out_dir, client, workers)
    return rows


def _judge_all(rows, cases, out_dir, client, workers) -> None:
    by = {(r["task"], r["case"], r["candidate"]): r for r in rows}
    pairs = []
    for task in graders.RUBRICS:
        base, *others = CANDIDATES[task]
        for case in cases[task]:
            pairs += [(task, case, by[task, case["id"], str(base)], by[task, case["id"], str(c)],
                       judge.judge_for(base.model, c.model)) for c in others]

    def one(pair):
        task, case, base, other, model = pair
        verdict = {"task": task, "case": case["id"], "incumbent": base["candidate"],
                   "challenger": other["candidate"], "judge": model}
        if base["error"] or other["error"]:
            return {**verdict, "result": "error", "reasons": [base["error"], other["error"]]}
        try:
            return {**verdict, **judge.compare(client, model, task, case, base["output"], other["output"])}
        except Exception as exc:
            return {**verdict, "result": "error", "reasons": [str(exc)[:200]]}

    with ThreadPoolExecutor(workers) as pool, (out_dir / "judgements.jsonl").open("w", encoding="utf-8") as fh:
        for row in pool.map(one, pairs):
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _load(path: Path) -> list:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def report(out_dir: Path) -> str:
    rows, verdicts = _load(out_dir / "results.jsonl"), _load(out_dir / "judgements.jsonl")
    # A case one model never got to answer is dropped for every model, so all of
    # them are scored on the same cases.
    dropped = {(r["task"], r["case"]) for r in rows if r["not_run"]}
    rows = [r for r in rows if (r["task"], r["case"]) not in dropped]
    verdicts = [v for v in verdicts if (v["task"], v["case"]) not in dropped]
    out = ["## Model comparison", "",
           "The first model in each table is what the app uses today. Ranges are 95% intervals; "
           "where they overlap, this test did not find a difference. Rows with different judges can't be compared with each other.", ""]
    if dropped:
        out += [f"**{len(dropped)} cases left out** because a call was refused at the spending cap "
                "or the service was busy: " + ", ".join(sorted(c for _, c in dropped)) + ".", ""]
    for task, cands in CANDIDATES.items():
        judged = task in graders.RUBRICS
        out += [f"### {task}", "",
                "| Model | " + ("Win / tie / loss vs today" if judged else "Passed (95% range)")
                + " | Errors | Cost per call | Median seconds |", "|---|---|---|---|---|"]
        for i, cand in enumerate(cands):
            mine = [r for r in rows if r["task"] == task and r["candidate"] == str(cand)]
            costs = [r["cost_usd"] for r in mine if r["cost_usd"]]
            if judged:
                res = [v["result"] for v in verdicts
                       if v["task"] == task and v["challenger"] == str(cand)]
                score = "today's model" if i == 0 else \
                    (f"{res.count('win')} / {res.count('tie')} / {res.count('loss')}, "
                     f"judged by {judge.judge_for(cands[0].model, cand.model)}")
                if res.count("error"):
                    score += f" ({res.count('error')} not judged)"
            else:
                # Repeats of one case are not independent, so the interval is over
                # cases: a case counts as passed when most of its repeats pass.
                by_case: dict = {}
                for r in mine:
                    by_case.setdefault(r["case"], []).append(r["grade"]["pass"])
                ok = sum(sum(v) * 2 > len(v) for v in by_case.values())
                lo, hi = graders.wilson(ok, len(by_case))
                score = f"{ok}/{len(by_case)} ({lo:.0%}–{hi:.0%})"
                if task == "continuity.verify":
                    score += (f"; missed {sum(r['grade'].get('missed', False) for r in mine)}, "
                              f"false alarms {sum(r['grade'].get('false_alarm', False) for r in mine)}"
                              f" of {len(mine)} runs")
            cost = f"${statistics.mean(costs):.4f}" if costs else "unknown"
            secs = statistics.median(r["secs"] for r in mine) if mine else 0
            out.append(f"| {cand} | {score} | {sum(bool(r['error']) for r in mine)}/{len(mine)} "
                       f"| {cost} | {secs:.1f} |")
        out.append("")
    return "\n".join(out)
