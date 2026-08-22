"""Tests for review_service liveness/self-heal (GW3 P0 pending-sentinel wedge).

``has_running_review`` gates "one review in flight per project". A review is
created with ``job_id="pending"`` and its background job is submitted
milliseconds later; if the process crashes in that window the sentinel is never
replaced, and treating it as forever-live wedges the guard permanently. These
tests pin the grace-window reap that heals it. Uses the mongomock ``db`` swap,
same pattern as the other service unit tests.
"""

from datetime import datetime, timedelta, timezone

import mongomock
import pytest

from app.core.database import db


@pytest.fixture()
def reviews_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("reviews_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def _insert_pending_review(reviews_db, rs, project_id, age_seconds, rid):
    created = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    reviews_db[rs.REVIEWS].insert_one({
        "_id": rid,
        "project_id": project_id,
        "version_number": 1,
        "status": "running",
        "job_id": "pending",
        "created_at": created,
    })


def test_stale_pending_sentinel_is_reaped_and_unblocks(reviews_db):
    from app.services import review_service as rs

    _insert_pending_review(reviews_db, rs, "p", age_seconds=120, rid="stale")

    assert rs.has_running_review("p") is False          # no longer blocks a new review
    reaped = reviews_db[rs.REVIEWS].find_one({"_id": "stale"})
    assert reaped["status"] == "failed"                 # healed in place


def test_fresh_pending_sentinel_still_counts_live(reviews_db):
    from app.services import review_service as rs

    _insert_pending_review(reviews_db, rs, "p", age_seconds=5, rid="fresh")

    assert rs.has_running_review("p") is True           # protects the create->submit gap
    still = reviews_db[rs.REVIEWS].find_one({"_id": "fresh"})
    assert still["status"] == "running"                 # untouched within grace


# --- GW3 P0 review fix F: the reap must never race the submit into a
# --- reaped-but-running double-bill --------------------------------------------

def test_set_job_id_refuses_on_failed_review(reviews_db):
    """A review reaped in the create->submit gap must not get its job_id
    attached afterwards — the sentinel stays, the review stays failed."""
    from app.services import review_service as rs

    _insert_pending_review(reviews_db, rs, "p", age_seconds=120, rid="r1")
    reviews_db[rs.REVIEWS].update_one(
        {"_id": "r1"}, {"$set": {"status": "failed", "error": "reaped"}})

    assert rs.set_job_id("r1", "job-42") is False
    row = reviews_db[rs.REVIEWS].find_one({"_id": "r1"})
    assert row["job_id"] == "pending"                   # not attached
    assert row["status"] == "failed"


def test_set_status_conditional_never_resurrects_reaped_review(reviews_db):
    from app.services import review_service as rs

    _insert_pending_review(reviews_db, rs, "p", age_seconds=120, rid="r1")
    reviews_db[rs.REVIEWS].update_one(
        {"_id": "r1"}, {"$set": {"status": "failed", "error": "reaped"}})

    ok = rs.set_status("r1", "done", expected_status="running", depth="letter")
    assert ok is False
    assert reviews_db[rs.REVIEWS].find_one({"_id": "r1"})["status"] == "failed"


def test_reap_is_conditional_does_not_clobber_intervening_state(reviews_db, monkeypatch):
    """The reap write itself filters on (job_id=='pending', status=='running')
    — if the submitter attached a real job id between the read and the write,
    the reap must miss instead of failing a genuinely-running review."""
    from app.services import review_service as rs

    _insert_pending_review(reviews_db, rs, "p", age_seconds=120, rid="r1")

    collection = reviews_db[rs.REVIEWS]
    original_find = collection.find

    def racing_find(*args, **kwargs):
        docs = list(original_find(*args, **kwargs))
        # submit lands right after the read: a real job id is attached
        collection.update_one({"_id": "r1"}, {"$set": {"job_id": "job-live"}})
        return iter(docs)

    monkeypatch.setattr(collection, "find", racing_find)

    rs.has_running_review("p")

    row = collection.find_one({"_id": "r1"})
    assert row["status"] == "running"                   # NOT reaped post-submit


def test_reaped_then_submitted_review_spends_nothing_and_stays_failed(reviews_db, monkeypatch):
    """End-to-end F scenario: the review is reaped in the create->submit gap;
    the job still starts (it was already queued). run_review must early-exit
    with ZERO provider calls and the review stays failed."""
    from app.services import review_pipeline, review_service as rs

    _insert_pending_review(reviews_db, rs, "p", age_seconds=120, rid="r1")
    assert rs.has_running_review("p") is False          # reap fires
    assert rs.set_job_id("r1", "job-42") is False       # submit refused

    calls = {"n": 0}

    def exploding_provider(*a, **k):
        calls["n"] += 1
        raise AssertionError("provider must not be called for a reaped review")

    monkeypatch.setattr(review_pipeline, "get_provider", exploding_provider)

    class Ctx:
        job_id = "job-42"
        def emit(self, *a, **k):
            pass

    result = review_pipeline.run_review(Ctx(), "p", "r1", "letter")

    assert calls["n"] == 0                              # zero spend
    assert result["status"] == "failed"
    assert reviews_db[rs.REVIEWS].find_one({"_id": "r1"})["status"] == "failed"


# --- GW3 Phase 2 Group E: letter citation pids (mirror LetterDoc/letterMd) ----


def test_letter_citation_pids_mirror_letterdoc_scheme():
    from app.services import review_service as rs

    review = {
        "_id": "rev9",
        # A heading block with trailing prose splits into TWO toBlocks blocks;
        # the second para is a third block. No "Dear" → greet pid present.
        "letter_md": "## The overall read\nYou have bones here.\n\nA closing paragraph.",
        "scorecard": [{"dimension": "voice"}, {"dimension": "pacing"}],
        "anchored": [
            {"_id": "i1", "state": "open"},
            {"_id": "i2", "state": "dismissed"},   # closed → no plan pid
        ],
        "general_notes": [{"_id": "i3", "state": "open"}],
    }

    pids = rs.letter_citation_pids(review)

    assert pids == {
        "lt-rev9-greet",
        "lt-rev9-open-0",   # heading "The overall read"
        "lt-rev9-open-1",   # split-off prose "You have bones here."
        "lt-rev9-open-2",   # "A closing paragraph."
        "score-voice",
        "score-pacing",
        "plan-i1",
        "plan-i3",
        "lt-rev9-sign",
    }


def test_letter_citation_pids_own_greeting_suppresses_house_greet():
    from app.services import review_service as rs

    review = {"_id": "r", "letter_md": "Dear writer,\n\nThe read is strong."}
    pids = rs.letter_citation_pids(review)

    assert "lt-r-greet" not in pids          # md brought its own "Dear …"
    assert "lt-r-open-0" in pids             # "Dear writer," block
    assert "lt-r-open-1" in pids             # the body paragraph
    assert "lt-r-sign" in pids


def test_letter_citation_pids_empty_for_none():
    from app.services import review_service as rs

    assert rs.letter_citation_pids(None) == set()
    assert rs.letter_citation_pids({}) == set()


def test_latest_letter_pids_uses_newest_review(reviews_db):
    from app.services import review_service as rs

    reviews_db[rs.REVIEWS].insert_many([
        {"_id": "old", "project_id": "p", "status": "done",
         "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
         "letter_md": "Old letter.", "scorecard": []},
        {"_id": "new", "project_id": "p", "status": "done",
         "created_at": datetime(2026, 6, 1, tzinfo=timezone.utc),
         "letter_md": "## Fresh\nnew letter.", "scorecard": [{"dimension": "voice"}]},
    ])

    pids = rs.latest_letter_pids("p")

    assert "score-voice" in pids             # from the NEW review
    assert "lt-new-sign" in pids
    assert "lt-old-sign" not in pids         # the old review is not consulted


def test_latest_letter_pids_empty_when_no_reviews(reviews_db):
    from app.services import review_service as rs

    assert rs.latest_letter_pids("p") == set()


# --- GW3.2 F18: BOOT reap of orphaned review rows -----------------------------
#
# Reviews run on the same daemon-thread model as jobs: a server restart kills the
# review job thread but leaves a "running" review row behind, with no boot cleanup
# of its own (the lazy has_running_review heal only fires when someone asks). A
# boot reaper mirrors reap_orphaned_jobs so a fresh server never shows ghost
# "running" reviews.


def test_reap_orphaned_reviews_fails_running_rows_idempotently(reviews_db):
    from app.services import review_service as rs
    from app.services.job_service import ORPHANED_ERROR_PREFIX

    reviews_db[rs.REVIEWS].insert_many([
        {"_id": "r1", "project_id": "p", "status": "running", "job_id": "j1"},
        # still at the pending sentinel — also "running", also a boot orphan
        {"_id": "r2", "project_id": "p", "status": "running", "job_id": "pending"},
        {"_id": "r3", "project_id": "p", "status": "done", "job_id": "j3"},
        {"_id": "r4", "project_id": "p", "status": "failed", "job_id": "j4"},
    ])

    assert rs.reap_orphaned_reviews() == 2
    r1 = reviews_db[rs.REVIEWS].find_one({"_id": "r1"})
    assert r1["status"] == "failed"
    assert r1["error"].startswith(ORPHANED_ERROR_PREFIX)
    r2 = reviews_db[rs.REVIEWS].find_one({"_id": "r2"})
    assert r2["status"] == "failed"
    assert r2["error"].startswith(ORPHANED_ERROR_PREFIX)
    # terminal rows untouched
    assert reviews_db[rs.REVIEWS].find_one({"_id": "r3"})["status"] == "done"
    assert reviews_db[rs.REVIEWS].find_one({"_id": "r4"}).get("error") is None

    assert rs.reap_orphaned_reviews() == 0              # idempotent


def test_lifespan_reaps_orphaned_reviews_on_startup(reviews_db, monkeypatch):
    """F18: guard that ``main.lifespan`` runs the review boot reaper right after
    the job reaper — a running review left behind by a restart must be healed."""
    from fastapi.testclient import TestClient

    from app.core.database import db as db_singleton
    from app.services import review_service as rs
    from app.services.job_service import ORPHANED_ERROR_PREFIX
    from app.main import app

    # lifespan calls db.connect() which would clobber the mongomock swap with a
    # real MongoClient — stub it so the app keeps using the test db.
    monkeypatch.setattr(db_singleton, "connect", lambda: None)

    reviews_db[rs.REVIEWS].insert_one({"_id": "rev-orph", "project_id": "p",
                                       "status": "running", "job_id": "job-x"})
    with TestClient(app):
        row = reviews_db[rs.REVIEWS].find_one({"_id": "rev-orph"})
        assert row["status"] == "failed"
        assert row["error"].startswith(ORPHANED_ERROR_PREFIX)
