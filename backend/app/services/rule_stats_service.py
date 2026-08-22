"""Rule fired/dismissed counters (Phase 5, voice-studio plan §5.1 — DM2).

Studio's Rules panel pairs two LIFETIME counts per calibration/editorial rule:

* **fired N** — how often a review issue *named* the rule. A rule can fire on an
  issue the writer never touched, so "fired" has NO ledger outcome event; it is a
  pure aggregation over ``review_issues`` whose ``rule_ids`` contains the rule.
* **dismissed M** — how often the writer dismissed an issue that named the rule.
  A dismissal *is* a ledger outcome event: ``reviews.py:dismiss_issue`` appends
  ``{issue_id, action:"dismissed", reason, rule_ids:[...], at}`` to the
  comments-pass ledger entry's ``outcome_events`` (the ``rule_ids`` enrichment is
  the V6 change). Dismissed M = the all-time count of such events whose
  ``rule_ids`` contains the rule — a pure ``ledger_entries.outcome_events``
  aggregation, no join.

**Counters are LIFETIME — no time window (USER DECISION, 2026-07-05).** A
wall-clock window misbehaves across usage patterns (an idle month makes an
annoying rule look fresh; a daily writer saturates any window). There is NO date
predicate anywhere in these aggregations; the event ``at`` stamp is audit-only.
No new counters collection — both numbers derive from collections that already
exist. The "retire?" hint fires at ``dismissed >= RULE_RETIRE_HINT_DISMISSALS``
(default 3 — roadmap DM2 "3+ times").
"""
from __future__ import annotations

from typing import Dict, Iterable, List

from app.core.config import settings
from app.core.database import db

ISSUES = "review_issues"
LEDGER = "ledger_entries"


def _fired_count(rule_id: str) -> int:
    """All-time count of review issues that named ``rule_id`` (fired). No date
    predicate — lifetime by construction."""
    return db.db[ISSUES].count_documents({"rule_ids": rule_id})


def _dismissed_counts(rule_ids: Iterable[str]) -> Dict[str, int]:
    """One pass over every ledger entry carrying dismissal events, tallying how
    many name each requested rule. Lifetime — every ``dismissed`` event counts
    identically regardless of its ``at`` stamp."""
    wanted = set(rule_ids)
    counts: Dict[str, int] = {rid: 0 for rid in wanted}
    if not wanted:
        return counts
    # Only entries that actually carry outcome events are worth scanning.
    cursor = db.db[LEDGER].find(
        {"outcome_events": {"$ne": []}}, {"outcome_events": 1, "_id": 0}
    )
    for entry in cursor:
        for event in entry.get("outcome_events") or []:
            if event.get("action") != "dismissed":
                continue
            # De-dup within the event: one dismissal naming a rule twice is still
            # ONE dismissal (a duplicated id must not trip the retire hint early).
            for rid in set(event.get("rule_ids") or []):
                if rid in counts:
                    counts[rid] += 1
    return counts


def rule_counters_bulk(rule_ids: List[str]) -> Dict[str, dict]:
    """Lifetime ``{rule_id: {fired, dismissed, retire_hint}}`` for many rules.

    ``retire_hint`` is a derived boolean: ``dismissed >= RULE_RETIRE_HINT_DISMISSALS``
    (the display pairs both numbers so the writer judges the rate — §5.1)."""
    ids = list(dict.fromkeys(rule_ids or []))  # de-dup, preserve order
    dismissed = _dismissed_counts(ids)
    threshold = settings.RULE_RETIRE_HINT_DISMISSALS
    out: Dict[str, dict] = {}
    for rid in ids:
        d = dismissed.get(rid, 0)
        out[rid] = {
            "fired": _fired_count(rid),
            "dismissed": d,
            "retire_hint": d >= threshold,
        }
    return out


def rule_counters(rule_id: str) -> dict:
    """Lifetime counters for a single rule (see :func:`rule_counters_bulk`)."""
    return rule_counters_bulk([rule_id])[rule_id]
