"""Tests for the background job service + SSE events (Phase 0, docs/fdd.md §4).

Jobs are persisted (survive client disconnects/refreshes); their event streams
are replayable: a fresh SSE connection first replays persisted events, then
tails live ones until the job reaches a terminal state.
"""

import json
import threading
import time

import mongomock
import pytest

from app.core.database import db


@pytest.fixture()
def jobs_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("jobs_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def wait_for(predicate, timeout=5.0, interval=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class TestJobLifecycle:
    def test_submit_runs_target_and_persists_result(self, jobs_db):
        from app.services.job_service import submit_job, get_job

        def target(ctx):
            ctx.emit("delta", {"text": "chunk-1"})
            return {"artifact": "the-concept"}

        job_id = submit_job("concept", target, project_id="proj-1")

        assert wait_for(lambda: get_job(job_id)["status"] == "done")
        job = get_job(job_id)
        assert job["type"] == "concept"
        assert job["project_id"] == "proj-1"
        assert job["result"] == {"artifact": "the-concept"}
        assert job["error"] is None
        assert job["finished_at"] is not None

    def test_failing_target_marks_job_failed_with_sanitized_error(self, jobs_db):
        """P1 boundary 2: a target that raises a provider/internal exception ends
        the job ``failed`` with a leak-free human ``error`` — the raw provider
        string (embedded here as the SDK provider embeds it) goes only to logs."""
        from app.services.job_service import submit_job, get_job

        def target(ctx):
            raise RuntimeError("Anthropic SDK error: 529 overloaded_error: Overloaded")

        job_id = submit_job("concept", target)
        assert wait_for(lambda: get_job(job_id)["status"] == "failed")
        err = get_job(job_id)["error"]
        assert isinstance(err, str) and err.strip()
        for needle in ("Anthropic", "SDK error", "Traceback", "claude-", "/app/", "C:\\", "\\"):
            assert needle not in err, f"leaked {needle!r} in job error: {err!r}"

    def test_events_are_persisted_in_order(self, jobs_db):
        from app.services.job_service import submit_job, get_job, get_events

        def target(ctx):
            ctx.emit("delta", {"text": "one"})
            ctx.emit("delta", {"text": "two"})
            ctx.emit("artifact", {"ref": "abc"})
            return {}

        job_id = submit_job("chapter", target)
        assert wait_for(lambda: get_job(job_id)["status"] == "done")

        events = get_events(job_id)
        kinds = [e["kind"] for e in events]
        # status transitions are emitted automatically around user events
        assert kinds[0] == "status"                       # running
        assert kinds[1:4] == ["delta", "delta", "artifact"]
        assert kinds[-1] == "status"                      # done
        seqs = [e["seq"] for e in events]
        assert seqs == sorted(seqs)

    def test_jobs_listable_by_project(self, jobs_db):
        from app.services.job_service import submit_job, get_job, list_jobs

        j1 = submit_job("concept", lambda ctx: {}, project_id="p1")
        j2 = submit_job("outline", lambda ctx: {}, project_id="p1")
        submit_job("concept", lambda ctx: {}, project_id="p2")
        assert wait_for(lambda: all(get_job(j)["status"] == "done" for j in (j1, j2)))

        p1_jobs = list_jobs(project_id="p1")
        assert len(p1_jobs) == 2

    def test_exclusive_submit_is_atomic_one_active_per_project_type(self, jobs_db):
        """Group C5: an exclusive submit inserts under a partial UNIQUE index over
        active rows, so a second concurrent same-(project,type) submit is rejected
        atomically (JobInFlightError with the winner's id) — the TOCTOU backstop
        behind the check-then-act guard. The slot frees when the job goes terminal."""
        from app.services.job_service import (
            submit_job, get_job, JobInFlightError)

        release = threading.Event()
        started = threading.Event()

        def slow(ctx):
            started.set()
            release.wait(5)
            return {}

        job1 = submit_job("table.turn", slow, project_id="p", exclusive=True)
        assert started.wait(5)  # job1 holds the active slot

        with pytest.raises(JobInFlightError) as ei:
            submit_job("table.turn", lambda ctx: {}, project_id="p", exclusive=True)
        assert ei.value.job_id == job1                      # points at the winner
        # a DIFFERENT type is not blocked (index is per (project, type))
        other = submit_job("review", lambda ctx: {}, project_id="p", exclusive=True)
        assert wait_for(lambda: get_job(other)["status"] == "done")

        release.set()
        assert wait_for(lambda: get_job(job1)["status"] == "done")
        # slot freed on terminal → a new exclusive submit of the same type succeeds
        job3 = submit_job("table.turn", lambda ctx: {}, project_id="p", exclusive=True)
        assert wait_for(lambda: get_job(job3)["status"] == "done")


class TestSseEndpoint:
    @pytest.fixture()
    def client(self, jobs_db):
        from fastapi.testclient import TestClient
        from app.main import app
        return TestClient(app)

    def test_sse_replays_persisted_events_and_closes_after_done(self, client, jobs_db):
        from app.services.job_service import submit_job, get_job

        gate = threading.Event()

        def target(ctx):
            ctx.emit("delta", {"text": "hello "})
            gate.wait(timeout=5)
            ctx.emit("delta", {"text": "world"})
            return {"ok": True}

        job_id = submit_job("concept", target)
        # first delta persisted before we connect; second arrives while connected
        assert wait_for(lambda: len(__import__("app.services.job_service", fromlist=["get_events"]).get_events(job_id)) >= 2)

        received = []
        with client.stream("GET", f"/jobs/{job_id}/events") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            gate.set()
            for line in response.iter_lines():
                received.append(line)
                if '"done"' in line:
                    break

        data_lines = [l for l in received if l.startswith("data:")]
        payloads = [json.loads(l[5:].strip()) for l in data_lines]
        texts = [p.get("text") for p in payloads if "text" in p]
        assert texts == ["hello ", "world"]
        assert get_job(job_id)["status"] == "done"

    def test_get_job_endpoint(self, client, jobs_db):
        from app.services.job_service import submit_job, get_job

        job_id = submit_job("concept", lambda ctx: {"a": 1})
        assert wait_for(lambda: get_job(job_id)["status"] == "done")

        resp = client.get(f"/jobs/{job_id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "done"
        assert body["result"] == {"a": 1}

    def test_unknown_job_404(self, client, jobs_db):
        assert client.get("/jobs/nope").status_code == 404

    def test_list_jobs_endpoint_type_status_limit_filters(self, client, jobs_db):
        """GET /jobs?project_id=&type=&status=&limit= filters server-side and
        returns the NEWEST matching, keeping the ``result`` field (the frontend
        reads result.continuity from this endpoint)."""
        from datetime import datetime, timedelta, timezone

        from app.services.job_service import JOBS

        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        specs = [
            ("concept", "done"),
            ("outline", "done"),
            ("concept", "failed"),
            ("concept", "done"),
            ("concept", "done"),
        ]
        for i, (t, s) in enumerate(specs):
            db.db[JOBS].insert_one({
                "_id": f"j{i}", "type": t, "status": s, "project_id": "p1",
                "created_at": base + timedelta(minutes=i),
                "result": {"continuity": {"ok": True}},
            })

        resp = client.get("/jobs", params={
            "project_id": "p1", "type": "concept", "status": "done", "limit": 2,
        })
        assert resp.status_code == 200
        body = resp.json()
        assert [j["id"] for j in body] == ["j4", "j3"]  # newest matching first
        assert all(j["type"] == "concept" and j["status"] == "done" for j in body)
        assert body[0]["result"]["continuity"] == {"ok": True}  # result preserved

    def test_dev_stream_endpoint_emits_incremental_chunks(self, client, jobs_db, monkeypatch):
        """Done-criterion 5: an SSE test endpoint relays token deltas as
        separate chunks. Force the synthetic path: a unit test must never hit
        the live API (with credentials configured, the endpoint would make a
        real, billed call and chunk counts become nondeterministic)."""
        monkeypatch.setattr(
            "app.services.provider_factory._sdk_credentials_available", lambda: False
        )
        received = []
        with client.stream("GET", "/jobs/dev/stream-test") as response:
            assert response.status_code == 200
            for line in response.iter_lines():
                received.append(line)
                if "stream-complete" in line:
                    break
        deltas = [l for l in received if l.startswith("data:") and "stream-complete" not in l]
        assert len(deltas) >= 5  # many small chunks, not one blob


class TestOrphanReaper:
    def test_orphaned_prefix_is_the_stable_discriminator(self):
        from app.services import job_service

        assert job_service.ORPHANED_ERROR_PREFIX == "orphaned:"

    def test_reap_orphaned_jobs_fails_every_non_terminal_row_once(self, jobs_db):
        from app.services import job_service

        db.db["jobs"].insert_one({"_id": "j1", "type": "table.turn", "project_id": "p",
                                  "status": "running", "active": True})
        db.db["jobs"].insert_one({"_id": "j2", "type": "review", "project_id": "p",
                                  "status": "queued"})
        db.db["jobs"].insert_one({"_id": "j3", "type": "review", "project_id": "p",
                                  "status": "done"})
        assert job_service.reap_orphaned_jobs() == 2
        j1 = db.db["jobs"].find_one({"_id": "j1"})
        assert j1["status"] == "failed" and j1["active"] is False and j1["finished_at"]
        assert j1["error"].startswith(job_service.ORPHANED_ERROR_PREFIX)
        assert db.db["jobs"].find_one({"_id": "j3"})["status"] == "done"   # terminal untouched
        assert job_service.reap_orphaned_jobs() == 0                        # idempotent

    def test_reap_orphaned_jobs_emits_terminal_status_event_per_row(self, jobs_db):
        """F17: a client tailing a boot-reaped job's SSE stream must see its
        terminal transition — so the boot reaper appends a terminal ``status``
        event per reaped row into the events collection (and stays idempotent:
        a 2nd reap finds nothing and emits nothing)."""
        from app.services import job_service
        from app.services.job_service import get_events

        db.db["jobs"].insert_one({"_id": "orph", "type": "table.turn",
                                  "project_id": "p", "status": "running"})
        assert job_service.reap_orphaned_jobs() == 1

        status_events = [e for e in get_events("orph") if e["kind"] == "status"]
        assert status_events, "boot reap emitted no status event for the reaped job"
        assert status_events[-1]["data"]["status"] == "failed"

        before = len(get_events("orph"))
        assert job_service.reap_orphaned_jobs() == 0        # idempotent
        assert len(get_events("orph")) == before            # no new events

    def test_lazy_reap_error_is_visible_not_orphaned_prefixed(self, jobs_db):
        """F2: the age-based lazy reap in ``has_running_job`` cannot tell a dead
        worker thread from a merely-slow one, so a lazily-reaped job must render
        as a VISIBLE failure — its error must NOT carry ``ORPHANED_ERROR_PREFIX``
        (which the JobTray auto-clears as a ghost) and must say it timed out.
        Contrast the BOOT reaper, whose orphans ARE definitional (threads never
        survive a restart) and so keep the ghost-clear prefix."""
        from datetime import datetime, timedelta, timezone

        from app.services import job_service

        old = datetime.now(timezone.utc) - timedelta(seconds=7200)  # 2h → stale
        db.db["jobs"].insert_one({
            "_id": "slow", "type": "table.turn", "project_id": "p", "params": {},
            "status": "running", "created_at": old, "started_at": old,
            "finished_at": None, "result": None, "error": None,
        })
        # stale row is reaped and does NOT count as an in-flight job
        assert job_service.has_running_job("p", "table.turn") is None
        row = db.db["jobs"].find_one({"_id": "slow"})
        assert row["status"] == "failed" and row["active"] is False
        assert not row["error"].startswith(job_service.ORPHANED_ERROR_PREFIX)
        assert "timed out" in row["error"]


class TestBootReaperWiring:
    """F12: guard that ``main.lifespan`` actually runs the job boot reaper — a
    startup refactor that dropped the call would silently leave ghost jobs."""

    def test_lifespan_reaps_orphaned_jobs_on_startup(self, jobs_db, monkeypatch):
        from fastapi.testclient import TestClient

        from app.core.database import db as db_singleton
        from app.services import job_service
        from app.main import app

        # lifespan calls db.connect() which would clobber the mongomock swap with
        # a real MongoClient — stub it so the app keeps using the test db.
        monkeypatch.setattr(db_singleton, "connect", lambda: None)

        db.db["jobs"].insert_one({"_id": "boot-orph", "type": "table.turn",
                                  "project_id": "p", "status": "running",
                                  "active": True})
        with TestClient(app):
            row = db.db["jobs"].find_one({"_id": "boot-orph"})
            assert row["status"] == "failed"
            assert row["error"].startswith(job_service.ORPHANED_ERROR_PREFIX)


class TestListJobsFilters:
    def test_service_filters_by_type_status_limit_newest_first(self, jobs_db):
        from datetime import datetime, timedelta, timezone

        from app.services.job_service import JOBS, list_jobs

        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        specs = [
            ("concept", "done"),
            ("outline", "done"),
            ("concept", "failed"),
            ("concept", "done"),
            ("concept", "done"),
        ]
        for i, (t, s) in enumerate(specs):
            db.db[JOBS].insert_one({
                "_id": f"j{i}", "type": t, "status": s, "project_id": "p1",
                "created_at": base + timedelta(minutes=i), "result": None,
            })

        got = list_jobs(project_id="p1", job_type="concept", status="done", limit=2)
        assert [j["_id"] for j in got] == ["j4", "j3"]

        # type-only filter ignores status
        all_concept = list_jobs(project_id="p1", job_type="concept")
        assert {j["_id"] for j in all_concept} == {"j0", "j2", "j3", "j4"}


class TestCancel:
    def test_running_job_stops_at_its_next_check(self, jobs_db):
        from app.services import cancellation
        from app.services.job_service import cancel_job, get_events, get_job, submit_job

        started = threading.Event()
        after = []

        def target(ctx):
            started.set()
            while True:
                try:
                    cancellation.raise_if_canceled()
                except Exception:  # best-effort steps must not swallow a cancel
                    after.append("swallowed")
                time.sleep(0.01)

        job_id = submit_job("table.turn", target, project_id="p", exclusive=True)
        started.wait(2)
        assert cancel_job(job_id)["cancel_requested"] is True
        assert wait_for(lambda: get_job(job_id)["status"] == "canceled")
        job = get_job(job_id)
        assert job["active"] is False and job["finished_at"] and job["error"] is None
        assert get_events(job_id)[-1]["data"] == {"status": "canceled"}
        assert after == []

    def test_slot_frees_only_when_the_worker_has_stopped(self, jobs_db):
        from app.services.job_service import (
            JobInFlightError, cancel_job, get_job, submit_job)

        release = threading.Event()
        job_id = submit_job("table.turn", lambda ctx: release.wait(5) and None,
                            project_id="p", exclusive=True)
        cancel_job(job_id)
        with pytest.raises(JobInFlightError):
            submit_job("table.turn", lambda ctx: None, project_id="p", exclusive=True)
        release.set()
        assert wait_for(lambda: get_job(job_id)["status"] in ("done", "canceled"))

    def test_job_that_finished_first_stays_done(self, jobs_db):
        from app.services.job_service import cancel_job, get_job, submit_job

        job_id = submit_job("review", lambda ctx: {"ok": 1})
        assert wait_for(lambda: get_job(job_id)["status"] == "done")
        job = cancel_job(job_id)
        assert job["status"] == "done" and "cancel_requested" not in job

    def test_row_without_a_worker_is_canceled_directly(self, jobs_db):
        from app.services.job_service import cancel_job

        jobs_db.jobs.insert_one({"_id": "ghost", "status": "running", "active": True})
        job = cancel_job("ghost")
        assert job["status"] == "canceled" and job["active"] is False

    def test_unknown_job(self, jobs_db):
        from app.services.job_service import cancel_job

        assert cancel_job("nope") is None


class TestEventLog:
    def test_concurrent_writers_never_share_a_seq(self, jobs_db):
        from app.services.job_service import JobContext, get_events

        jobs_db.jobs.insert_one({"_id": "j", "status": "running"})
        ctx = JobContext("j")
        threads = [threading.Thread(target=lambda: [ctx.emit("delta", {}) for _ in range(20)])
                   for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert [e["seq"] for e in get_events("j")] == list(range(80))

    def test_log_written_before_the_counter_existed_is_continued(self, jobs_db):
        from app.services.job_service import JobContext, get_events

        jobs_db.jobs.insert_one({"_id": "old", "status": "running"})
        jobs_db.job_events.insert_many(
            [{"_id": str(i), "job_id": "old", "seq": i} for i in range(3)])
        ctx = JobContext("old")
        ctx.emit("delta", {})
        ctx.emit("delta", {})
        assert [e["seq"] for e in get_events("old")] == [0, 1, 2, 3, 4]

    def test_wait_returns_at_once_for_an_event_written_after_the_read(self, jobs_db):
        from app.services.job_service import JobContext, event_count, wait_for_event

        jobs_db.jobs.insert_one({"_id": "j", "status": "running"})
        seen = event_count()
        JobContext("j").emit("delta", {})
        t0 = time.time()
        wait_for_event(seen, timeout=5)
        assert time.time() - t0 < 1


class TestProgress:
    def test_label_carries_step_and_known_spend(self, jobs_db):
        from app.services.job_progress import emit_progress
        from app.services.job_service import JobContext, get_events

        jobs_db.jobs.insert_one({"_id": "j", "status": "running"})
        ctx = JobContext("j")
        emit_progress(ctx, 1, 2, "writing the letter")
        jobs_db.ledger_entries.insert_one({"job_id": "j", "cost_usd": 0.41})
        emit_progress(ctx, 2, 2, "marking the page")
        jobs_db.ledger_entries.insert_one({"job_id": "j", "cost_usd": None})
        emit_progress(ctx, 2, 2, "marking the page")
        assert [e["data"]["label"] for e in get_events("j")] == [
            "writing the letter · step 1 of 2",
            "marking the page · step 2 of 2 · $0.41 so far",
            "marking the page · step 2 of 2",  # an unpriced call: no false total
        ]


class TestCancelRoute:
    @pytest.fixture()
    def client(self, jobs_db):
        from fastapi.testclient import TestClient
        from app.main import app
        return TestClient(app)

    def test_cancel_returns_the_job_and_stream_ends(self, client, jobs_db):
        from app.services import cancellation
        from app.services.job_service import submit_job

        def target(ctx):
            while True:
                cancellation.raise_if_canceled()
                time.sleep(0.01)

        job_id = submit_job("table.turn", target, project_id="p")
        resp = client.post(f"/jobs/{job_id}/cancel")
        assert resp.status_code == 200 and resp.json()["id"] == job_id
        assert '"canceled"' in client.get(f"/jobs/{job_id}/events").text

    def test_cancel_unknown_job_404(self, client, jobs_db):
        assert client.post("/jobs/nope/cancel").status_code == 404

    def test_quiet_stream_sends_keepalives(self, client, jobs_db, monkeypatch):
        from app.core.config import settings
        from app.routers import jobs as jobs_router
        from app.services.job_service import submit_job

        monkeypatch.setattr(jobs_router, "_KEEPALIVE_SECS", 0.02)
        monkeypatch.setattr(settings, "JOB_EVENT_POLL_SECS", 0.02)
        job_id = submit_job("review", lambda ctx: time.sleep(0.3))
        assert ": keepalive" in client.get(f"/jobs/{job_id}/events").text
