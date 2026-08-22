"""GW3 P0 review fix J: one shared age helper instead of per-module copies
(document_service._older_than_minutes / review_service._older_than_seconds).

``age_exceeds(ts, seconds)`` takes a NON-None datetime — the None policy is a
per-call-site decision (cadence treats a missing timestamp as not-old; the
pending-reap treats it as stale) and must stay visible at those call sites.
"""

from datetime import datetime, timedelta, timezone

from app.services.time_utils import age_exceeds


def test_old_timestamp_exceeds():
    ts = datetime.now(timezone.utc) - timedelta(seconds=120)
    assert age_exceeds(ts, 60) is True


def test_fresh_timestamp_does_not_exceed():
    ts = datetime.now(timezone.utc) - timedelta(seconds=5)
    assert age_exceeds(ts, 60) is False


def test_naive_datetime_coerced_to_utc():
    # real PyMongo reads return naive UTC datetimes
    ts = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=120)
    assert age_exceeds(ts, 60) is True
    fresh = datetime.now(timezone.utc).replace(tzinfo=None)
    assert age_exceeds(fresh, 60) is False
