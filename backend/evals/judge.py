"""Blind pairwise judging, each pair shown in both orders.

Two judges share the work so that neither ever scores its own writing: each pair
goes to the first judge that isn't in it. The judge is never told which system
wrote what. A side wins only if it wins in both orders; a preference that
flips with position counts as a tie.
"""
from __future__ import annotations

import json

from evals.graders import RUBRICS
from evals.tasks import WRITERS

JUDGES = ("claude-opus-5-6", "claude-sonnet-5-6")
JUDGE_EFFORT = "medium"


def judge_for(*contestants: str) -> str:
    """The first judge whose model wrote neither response."""
    return next(j for j in JUDGES if j not in contestants)

_SYSTEM = (
    "You compare two responses written for a fiction writer who uses an editing app. "
    "Judge only by the criteria given. Longer is not better. Do not reward flattery. "
    "Choose tie when neither is clearly better for this writer.")
_SCHEMA = {"type": "object", "additionalProperties": False,
           "required": ["reason", "winner"],
           "properties": {"reason": {"type": "string"},
                          "winner": {"type": "string", "enum": ["first", "second", "tie"]}}}


def _prompt(task: str, case: dict, first: str, second: str) -> str:
    w = WRITERS[case["writer"]]
    asked = case.get("ask") or {"table.proposal": w["fix"],
                                "review.letter": "Give me a read of the whole piece."}.get(task, w["ask"])
    return (
        f"<writer>Age {w['age']}. {w['who']} Goal: {w['goal']}</writer>\n"
        f"<story>\n" + "\n\n".join(w["text"]) + "\n</story>\n"
        + (f"<passage>{w['quote']}</passage>\n" if task != "review.letter" else "")
        + f"<request>{asked}</request>\n\n<criteria>{RUBRICS[task]}</criteria>\n\n"
        f"<first>\n{first}\n</first>\n\n<second>\n{second}\n</second>\n\n"
        "Which response serves this writer better? Give a one-sentence reason, then the winner.")


def ask_judge(client, model: str, task: str, case: dict, first: str, second: str) -> dict:
    with client.messages.stream(
        model=model, max_tokens=8000, system=_SYSTEM,
        output_config={"effort": JUDGE_EFFORT,
                       "format": {"type": "json_schema", "schema": _SCHEMA}},
        messages=[{"role": "user", "content": _prompt(task, case, first, second)}],
    ) as stream:
        message = stream.get_final_message()
    if message.stop_reason != "end_turn":
        raise RuntimeError(f"judge stopped: {message.stop_reason}")
    return json.loads("".join(b.text for b in message.content if b.type == "text"))


def compare(client, model: str, task: str, case: dict, incumbent: str, challenger: str) -> dict:
    """``result`` is from the challenger's side: win, loss or tie."""
    a = ask_judge(client, model, task, case, incumbent, challenger)
    b = ask_judge(client, model, task, case, challenger, incumbent)
    votes = ({"second": 1, "first": -1}.get(a["winner"], 0),
             {"first": 1, "second": -1}.get(b["winner"], 0))
    result = "win" if votes == (1, 1) else "loss" if votes == (-1, -1) else "tie"
    return {"result": result, "votes": votes, "reasons": [a["reason"], b["reason"]]}
