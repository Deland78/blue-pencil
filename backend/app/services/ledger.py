"""AI-call ledger — the value/cost eval substrate (Phase 0, docs/fdd.md §2.9).

Every AI call (both providers) is recorded with full prompt/output text, token
counts, dollars, latency, and an ``outcome`` placeholder that later phases fill
in (accepted / dismissed / regenerated ...). Recording is strictly best-effort:
a ledger failure must never break a generation.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from app.core.database import db

logger = logging.getLogger(__name__)

COLLECTION = "ledger_entries"


def record_ai_call(
    *,
    workflow: Optional[str],
    provider: str,
    model: str,
    prompt: str,
    system_prompt: Optional[str],
    response,
    project_id: Optional[str] = None,
    job_id: Optional[str] = None,
    effort: Optional[str] = None,
) -> Optional[str]:
    """Insert a ledger row for one AI call. Returns the entry id, or None."""
    try:
        if db.db is None:
            return None
        entry_id = uuid.uuid4().hex
        db.db[COLLECTION].insert_one({
            "_id": entry_id,
            "ts": datetime.now(timezone.utc),
            "workflow": workflow,
            "provider": provider,
            "model": model,
            "prompt": prompt,
            "system_prompt": system_prompt,
            "output": response.content,
            "is_error": bool(response.is_error),
            "stop_reason": getattr(response, "stop_reason", None),
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "cache_read_tokens": response.cache_read_tokens,
            "cache_write_tokens": response.cache_write_tokens,
            "cost_usd": response.total_cost_usd,
            "duration_ms": response.duration_ms,
            "session_id": response.session_id or None,
            "project_id": project_id,
            "job_id": job_id,
            "effort": effort,
            "outcome_events": [],  # per-issue events appended by set_outcome
            "outcome": None,       # aggregate rollup, recomputed on each event
            "label": None,
            "category": None,
            "prompt_feedback": None,
            "output_feedback": None,
        })
        return entry_id
    except Exception:
        logger.warning("Ledger record failed (non-fatal)", exc_info=True)
        return None


# Analytics note: the auto-apply path records action "accepted" for a fix the
# writer never explicitly accepted — the request-time auto_apply opt-in stands
# in for the acceptance. If per-actor acceptance analytics ever need the split,
# disambiguate via the fix job's params (auto_apply=True) rather than a new
# action value here.
# "retired" (GW 3.4 D3): a canon fact used, then withdrawn — recorded on the
# extraction ledger entry by canon_service.retire_fact so the ledger keeps the
# full decision history. It has no all-of rollup of its own, so it lands in the
# catch-all (see _aggregate_outcome).
_OUTCOME_ACTIONS = {"accepted", "rejected", "dismissed", "retired"}


def _aggregate_outcome(events: list) -> str:
    """Roll per-issue events up to one entry outcome: all accepted -> accepted,
    all dismissed/rejected -> dismissed, any mix -> partially_applied.

    "retired" (D3) has no all-of clause, so a lone ``{retired}`` and any
    ``{accepted, retired}`` mix both fall through to ``partially_applied`` —
    the honest rollup for a fact that was used and then withdrawn."""
    actions = {e.get("action") for e in events}
    if actions == {"accepted"}:
        return "accepted"
    if actions <= {"dismissed", "rejected"}:
        return "dismissed"
    return "partially_applied"


def job_cost(job_id: str) -> Optional[float]:
    """Dollars one job has spent so far, or ``None`` when that isn't known (a
    call on an unpriced model, or a failed read) — never a misleading $0."""
    try:
        rows = list(db.db[COLLECTION].find({"job_id": job_id}, {"cost_usd": 1}))
    except Exception:
        logger.warning("job_cost read failed (non-fatal)", exc_info=True)
        return None
    costs = [r.get("cost_usd") for r in rows]
    return None if None in costs else sum(costs)


def project_table_cost(project_id: str) -> dict:
    """Running desk (``table.*``) spend for one project.

    A Mongo ``$group`` AGGREGATE over the project's ``table.`` workflow rows
    (``table.editor`` / ``table.writer`` / ...) — the sum is computed in the DB,
    no documents transfer. An unpriced (``None``) ``cost_usd`` counts as ``0``
    (``$ifNull``). Returns ``{"total_usd": <float>, "ai_calls": <int>}`` where
    ``ai_calls`` is the number of ``table.%`` ledger rows — it counts PROVIDER
    CALLS, not conversation turns (a "both" turn is two calls). Best-effort: a
    missing/disconnected DB or a read failure degrades to zeros rather than
    breaking the cost meter."""
    try:
        if db.db is None:
            return {"total_usd": 0.0, "ai_calls": 0}
        # "Session cost at the table" includes the editorial letter when it was
        # requested FROM the table: those jobs run the review pipeline (workflow
        # ``review.letter``/``review.comments`` — not ``table.%``) but are tagged
        # ``params.source == "table"`` at submit, so we fold in their ledger rows
        # by a job_id join. A review run directly via /reviews carries no such tag
        # and is therefore excluded.
        table_job_ids = [
            j["_id"] for j in db.db["jobs"].find(
                {"project_id": project_id, "params.source": "table"}, {"_id": 1})
        ]
        or_clauses = [{"workflow": {"$regex": r"^table\."}}]
        if table_job_ids:
            or_clauses.append({"job_id": {"$in": table_job_ids}})
        pipeline = [
            {"$match": {"project_id": project_id, "$or": or_clauses}},
            {"$group": {"_id": None,
                        "total": {"$sum": {"$ifNull": ["$cost_usd", 0]}},
                        "n": {"$sum": 1}}},
        ]
        rows = list(db.db[COLLECTION].aggregate(pipeline))
        if not rows:
            return {"total_usd": 0.0, "ai_calls": 0}
        row = rows[0]
        return {"total_usd": float(row.get("total") or 0.0),
                "ai_calls": int(row.get("n") or 0)}
    except Exception:
        logger.warning("project_table_cost read failed (non-fatal)", exc_info=True)
        return {"total_usd": 0.0, "ai_calls": 0}


def set_outcome(entry_id: Optional[str], event: dict) -> None:
    """Append one per-issue outcome event to a ledger entry and recompute the
    entry's aggregate ``outcome`` (best-effort).

    ``event`` = ``{issue_id, action, reason?, rule_ids?, at?}`` where ``action``
    is one of ``accepted`` | ``rejected`` | ``dismissed`` | ``retired`` (the last
    is the canon-retire verb, D3). ``rule_ids`` (Phase 5,
    §5.1) is the optional list of rule ids the dismissed issue named, so
    ``rule_stats_service`` can count "dismissed M" per rule as a pure ledger
    aggregation. A missing ``at`` is stamped now. An unknown action is a
    programmer error and raises ``ValueError`` (unlike DB failures, which are
    swallowed — a ledger write must never break a caller).
    """
    action = event.get("action")
    if action not in _OUTCOME_ACTIONS:
        raise ValueError(f"unknown outcome action: {action!r}")
    if not entry_id:
        return
    try:
        if db.db is None:
            return
        stamped = dict(event)
        stamped.setdefault("at", datetime.now(timezone.utc))
        # Atomically append the event with $push so two concurrent callers can
        # never lose one to a read-modify-write race (the old find_one → list
        # append → $set path could clobber an interleaved write). The aggregate
        # is a derived rollup: recompute it from a fresh re-read and $set. If a
        # concurrent event lands between our push and re-read, the aggregate
        # self-heals on the next event — but no EVENT is ever dropped.
        result = db.db[COLLECTION].update_one(
            {"_id": entry_id}, {"$push": {"outcome_events": stamped}}
        )
        if result.matched_count == 0:
            return
        entry = db.db[COLLECTION].find_one({"_id": entry_id})
        events = list((entry or {}).get("outcome_events") or [])
        db.db[COLLECTION].update_one(
            {"_id": entry_id},
            {"$set": {"outcome": _aggregate_outcome(events)}},
        )
    except Exception:
        logger.warning("Ledger outcome update failed (non-fatal)", exc_info=True)


def resolve_informational(entry_id: Optional[str], action: str) -> None:
    """Outcome for an INFORMATIONAL delivery (Phase 5, DM2 / Binding 3).

    Chat legs (``table.editor``/``table.writer``), the editorial ``review.letter``,
    and ``canon.ask`` never "decide" — they simply DELIVER. There is exactly one
    delivery event per row, so the outcome is set LAST-WRITE-WINS (reusing the
    :func:`replace_outcome` mechanism): a successful delivery resolves the row to
    ``accepted``; a later user dismiss overrides it to ``dismissed``. A distinct
    name from ``replace_outcome`` (whose docstring is about the SHARED pitch row)
    keeps intent legible at the call sites. ``action`` is ``accepted`` or
    ``dismissed``; an unknown action raises ``ValueError``. A null id is a no-op.
    Best-effort — a ledger write must never break the delivery/dismiss it records.
    """
    replace_outcome(entry_id, {"action": action})


def replace_outcome(entry_id: Optional[str], event: dict) -> None:
    """LAST-WRITE-WINS outcome for a SHARED ledger row (Group D3).

    All pitches of a riff segment come from ONE provider call and share ONE
    ledger row, so ``settle_pitch_ledger_outcome`` is the sole writer of that
    row's outcome and RE-derives it from the pitches' current states on every
    call. Unlike :func:`set_outcome` (append-only + aggregate over the whole
    history), this REPLACES the row's single outcome event and its aggregate, so
    a transient/racing settle (e.g. a take claimed ``taken`` then rolled back by a
    guard 409, seen by a sibling's settle) can never permanently poison the row to
    ``accepted``/``partially_applied`` forever — the authoritative final settle
    recomputes and wins. Best-effort: a ledger write must never break a decision.

    ``event`` = ``{action, ...}`` where ``action`` is ``accepted`` | ``rejected`` |
    ``dismissed`` (an unknown action is a programmer error → ``ValueError``).
    """
    action = event.get("action")
    if action not in _OUTCOME_ACTIONS:
        raise ValueError(f"unknown outcome action: {action!r}")
    if not entry_id:
        return
    try:
        if db.db is None:
            return
        stamped = dict(event)
        stamped.setdefault("at", datetime.now(timezone.utc))
        # One canonical event, recomputed aggregate — $set REPLACES both, so the
        # row reflects ONLY this (latest) settle. A single-action event's
        # aggregate is that action, so `outcome` == the recorded action.
        db.db[COLLECTION].update_one(
            {"_id": entry_id},
            {"$set": {"outcome_events": [stamped],
                      "outcome": _aggregate_outcome([stamped])}},
        )
    except Exception:
        logger.warning("Ledger outcome replace failed (non-fatal)", exc_info=True)
