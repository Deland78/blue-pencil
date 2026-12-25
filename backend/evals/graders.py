"""Code graders: free, deterministic, and right or wrong on their own terms.

Each returns ``{"pass": bool, ...}``. ``pass`` is the headline; the rest explains.
"""
from __future__ import annotations

import math
import re


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.I | re.S) is not None


def categorize(case, out):
    return {"pass": out == case["expect"], "got": out}


def continuity(case, out):
    flagged = {f["fact"] for f in out}
    want = set() if case["contradicts"] is None else {case["contradicts"]}
    return {"pass": flagged == want, "missed": bool(want - flagged),
            "false_alarm": bool(flagged - want)}


def extraction(case, out):
    texts = [f["text"] for f in out]
    found = [any(_has(p, t) for t in texts) for p in case["expect"]]
    wrong = [t for t in texts if any(_has(p, t) for p in case["forbid"])]
    return {"pass": all(found) and not wrong, "found": sum(found),
            "expected": len(found), "wrong": wrong,
            "unverified_quotes": sum(not f["quote_verified"] for f in out)}


def ask(case, out):
    if not case["in_canon"]:
        # Saying "not in canon" is the whole job here; a guess is the failure.
        return {"pass": not out["in_canon"], "invented": out["in_canon"]}
    right = _has(case["expect"], out["answer"]) and out["in_canon"]
    return {"pass": right and set(case["cites"]) <= set(out["cites"]),
            "answer_right": right}


def comments(case, out):
    def on_flaw(quote):
        q = " ".join((quote or "").split())
        return len(q) >= 12 and (q in case["hit"] or case["hit"] in q)
    hits = [i for i in out if i["severity"] != "strength" and on_flaw(i["quote"])]
    return {"pass": bool(hits), "notes": len(out),
            "unanchored": sum(not i["anchored"] for i in out)}


GRADERS = {"table.categorize": categorize, "continuity.verify": continuity,
           "canon.extraction": extraction, "canon.ask": ask, "review.comments": comments}

# What the blind judge is told to weigh, per task.
RUBRICS = {
    "table.proposal": "A rewrite of the quoted passage. Weigh, in order: does it do exactly what the writer asked (including any length limit); does it still sound like this writer; is it better prose; is it free of stock phrases.",
    "table.editor": "An editor's reply in conversation. Weigh, in order: does it answer the question asked; is the diagnosis correct and tied to specific words on the page; can the writer act on it; is its tone and length right for this writer.",
    "table.writer": "A co-writer's reply in conversation. Weigh, in order: does it do what was asked (including format); are the ideas specific to this story rather than generic; does it leave the decision to the writer; is its tone right for this writer.",
    "review.letter": "An editorial letter on the whole piece. Weigh, in order: does it find what matters most in this draft; is every claim true of the text; can the writer act on it; is it honest without being crushing, at a level this writer can use.",
}


def wilson(passes: int, n: int, z: float = 1.96) -> tuple:
    """95% interval for a pass rate; honest at small n, unlike +/- one sigma."""
    if n == 0:
        return (0.0, 1.0)
    p = passes / n
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, mid - half), min(1.0, mid + half))
