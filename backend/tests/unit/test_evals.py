"""The eval harness itself: free checks that money and grading can't go wrong."""
import json
import threading

import pytest

from app.core.config import settings
from evals import compare_models as cm
from evals import graders, judge
from evals.meter import Budget
from evals.tasks import CASES, WRITERS


def test_concurrent_reservations_never_pass_the_cap():
    budget, held = Budget(1.0), []

    def grab():
        for _ in range(50):
            if budget.reserve(0.03):
                held.append(1)
    threads = [threading.Thread(target=grab) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(held) == 33 and budget.reserved <= 1.0


def test_spend_survives_a_crash_including_calls_in_flight(tmp_path):
    path = tmp_path / "spend.json"
    first = Budget(25, path)
    first.reserve(2)
    first.settle(2, 1.5)
    first.reserve(3)  # process dies here
    assert Budget(25, path).spent == pytest.approx(4.5)


ORACLE = {
    "table.categorize": lambda c: c["expect"],
    "continuity.verify": lambda c: [] if c["contradicts"] is None else [{"fact": c["contradicts"]}],
    "canon.ask": lambda c: {"answer": c.get("oracle", ""), "in_canon": c["in_canon"],
                            "cites": c["cites"]},
    "review.comments": lambda c: [{"severity": "must", "quote": c["hit"], "anchored": True}],
}
NULL = {
    "table.categorize": lambda c: "nonsense",
    # Flagging everything and flagging nothing must each fail somewhere.
    "continuity.verify": lambda c: [{"fact": i} for i in range(len(c["facts"]))],
    "canon.extraction": lambda c: [],
    "canon.ask": lambda c: {"answer": "", "in_canon": not c["in_canon"], "cites": []},
    "review.comments": lambda c: [{"severity": "must", "quote": "", "anchored": False}],
}


@pytest.mark.parametrize("task", ["table.categorize", "continuity.verify", "review.comments"])
def test_a_perfect_answer_passes_every_case(task):
    for case in CASES[task]:
        assert graders.GRADERS[task](case, ORACLE[task](case))["pass"], case["id"]


@pytest.mark.parametrize("task", list(NULL))
def test_a_useless_answer_scores_badly(task):
    # Not zero: "nothing to record" and "flag the only fact" are sometimes right.
    cases = CASES[task]
    passed = sum(graders.GRADERS[task](c, NULL[task](c))["pass"] for c in cases)
    assert passed <= len(cases) / 2, f"{passed} of {len(cases)}"


def test_ask_answers_are_found_in_the_facts_they_should_cite():
    for case in CASES["canon.ask"]:
        if case["in_canon"] and case["id"] != "ask-01":  # needs a one-step inference
            cited = " ".join(case["facts"][i] for i in case["cites"])
            assert graders._has(case["expect"], cited), case["id"]


def test_the_passage_itself_states_nothing_forbidden():
    for case in CASES["canon.extraction"]:
        if not case["expect"]:
            continue  # nothing to record: any fact at all is forbidden
        assert not any(graders._has(p, case["text"]) for p in case["forbid"]), case["id"]


def test_a_case_missed_through_no_fault_of_the_model_is_dropped_for_all(tmp_path):
    a, b = (str(c) for c in cm.CANDIDATES["table.categorize"][:2])
    base = {"task": "table.categorize", "rep": 0, "cost_usd": 0.1, "secs": 1, "error": None}
    rows = [{**base, "case": "x", "candidate": a, "grade": {"pass": True}, "not_run": False},
            {**base, "case": "x", "candidate": b, "grade": {"pass": False}, "not_run": True},
            {**base, "case": "y", "candidate": a, "grade": {"pass": True}, "not_run": False},
            {**base, "case": "y", "candidate": b, "grade": {"pass": True}, "not_run": False}]
    (tmp_path / "results.jsonl").write_text("\n".join(map(json.dumps, rows)))
    (tmp_path / "judgements.jsonl").write_text("")
    text = cm.report(tmp_path)
    assert f"| {a} | 1/1" in text and f"| {b} | 1/1" in text and "1 cases left out" in text


def test_the_judge_must_agree_with_itself_in_both_orders(monkeypatch):
    case = {"id": "p", "writer": "zoe"}
    monkeypatch.setattr(judge, "ask_judge", lambda *a: {"reason": "", "winner": "first"})
    assert judge.compare(None, "m", "table.proposal", case, "old", "new")["result"] == "tie"
    monkeypatch.setattr(judge, "ask_judge", lambda c, m, t, k, first, second: {
        "reason": "", "winner": "first" if first == "new" else "second"})
    assert judge.compare(None, "m", "table.proposal", case, "old", "new")["result"] == "win"


def test_todays_models_lead_each_table_and_no_judge_scores_itself():
    today = {settings.SDK_MODEL_OPUS, settings.SDK_MODEL_SONNET, settings.SDK_MODEL_HAIKU}
    for task, cands in cm.CANDIDATES.items():
        assert cands[0].model in today, task
        for other in cands[1:] if task in graders.RUBRICS else ():
            assert judge.judge_for(cands[0].model, other.model) not in (cands[0].model, other.model)


def test_no_fable_anywhere():
    from evals import simulate
    used = {c.model for cands in cm.CANDIDATES.values() for c in cands}
    used |= {*judge.JUDGES, simulate.PERSONA_MODEL, settings.SDK_MODEL_OPUS,
             settings.SDK_MODEL_SONNET, settings.SDK_MODEL_HAIKU}
    assert not [m for m in used if "fable" in m or "mythos" in m]


def test_writers_quote_their_own_text():
    for w in WRITERS.values():
        assert any(w["quote"] in p for p in w["text"]), w["id"]
