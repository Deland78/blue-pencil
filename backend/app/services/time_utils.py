"""Shared time helpers (GW3 P0 review fix J).

One age check instead of per-module copies. Real PyMongo reads return NAIVE
UTC datetimes; the helper coerces before comparing so callers never have to.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def age_exceeds(ts: datetime, seconds: float) -> bool:
    """True when ``ts`` is more than ``seconds`` old.

    ``ts`` must be a datetime — the None policy is deliberately NOT decided
    here: whether a missing timestamp counts as old (review pending-reap: a
    sentinel that can't be dated can't be protected) or as fresh (autosave
    cadence: nothing to age against) is a call-site decision that should stay
    visible at the call site.
    """
    if ts.tzinfo is None:  # real PyMongo reads are naive UTC
        ts = ts.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - ts > timedelta(seconds=seconds)
