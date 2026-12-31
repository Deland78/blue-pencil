"""Background job service (Phase 0, docs/fdd.md §4).

All AI work runs through jobs: persisted in MongoDB (``jobs`` + ``job_events``
collections), executed on daemon threads (the app uses sync PyMongo
throughout), and observable over SSE. Because jobs and their events are
persisted, a client refresh or crash loses nothing — reconnecting replays the
event log and tails live events until the job reaches a terminal state.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.database import db
from app.core.indexes import ACTIVE_JOB_INDEX, ensure_index
from app.services import cancellation
from app.services.cancellation import JobCanceled
from app.services.user_errors import to_user_message

logger = logging.getLogger(__name__)

JOBS = "jobs"
EVENTS = "job_events"

TERMINAL_STATES = ("done", "failed", "canceled")

# The stable discriminator on the ``error`` field of an orphan-reaped job row.
# LOCKSTEP with the frontend ``ORPHANED_ERROR_PREFIX`` in frontend/src/workspace/
# api.ts — the JobTray filters orphaned ghosts by ``error.startsWith`` this exact
# string, so it must NEVER be reworded here without changing both.
ORPHANED_ERROR_PREFIX = "orphaned:"


class JobInFlightError(Exception):
    """An ``exclusive`` submit lost the atomic one-active-job race (C5): a job of
    the same ``(project_id, type)`` is already active. Carries the winner's id so
    the caller can 409 with a re-attach target. This is the TOCTOU backstop behind
    the check-then-act ``_guard_one_in_flight`` — not a substitute for it."""

    def __init__(self, job_id: str):
        super().__init__(f"a {job_id!r} job is already in flight")
        self.job_id = job_id


class JobContext:
    """Handed to job targets: lets them emit progress/delta/artifact events."""

    def __init__(self, job_id: str):
        self.job_id = job_id

    def emit(self, kind: str, data: Optional[Dict[str, Any]] = None) -> None:
        _append_event(self.job_id, kind, data or {})


def _now():
    return datetime.now(timezone.utc)


# Cancel flags of the jobs whose worker thread is alive in THIS process.
_live_jobs: Dict[str, threading.Event] = {}

# Notified after every event write so an SSE tail wakes at once instead of
# sleeping out its poll interval. One condition for all jobs is enough here: a
# spurious wake costs one indexed read.
_event_written = threading.Condition()
_event_count = 0


def event_count() -> int:
    """How many job events this process has written. Read it BEFORE reading the
    log and pass it to :func:`wait_for_event`, so an event written in between is
    never slept through."""
    return _event_count


def wait_for_event(seen: int, timeout: float) -> None:
    """Block until an event newer than ``seen`` is written, or ``timeout``."""
    with _event_written:
        _event_written.wait_for(lambda: _event_count != seen, timeout)


def _next_seq(job_id: str) -> int:
    """Allocate the job's next event number with one atomic increment on its row."""
    row = db.db[JOBS].find_one_and_update(
        {"_id": job_id}, {"$inc": {"event_seq": 1}},
        projection={"event_seq": 1}, return_document=ReturnDocument.AFTER)
    if row is not None and row["event_seq"] > 1:
        return row["event_seq"] - 1
    # First event, or a job whose log predates the counter: continue its log.
    last = db.db[EVENTS].find_one({"job_id": job_id}, sort=[("seq", -1)])
    if last is None:
        return 0
    seq = last["seq"] + 1
    db.db[JOBS].update_one({"_id": job_id}, {"$max": {"event_seq": seq + 1}})
    return seq


def _append_event(job_id: str, kind: str, data: Dict[str, Any]) -> None:
    global _event_count
    try:
        db.db[EVENTS].insert_one({
            "_id": uuid.uuid4().hex,
            "job_id": job_id,
            "seq": _next_seq(job_id),
            "ts": _now(),
            "kind": kind,
            "data": data,
        })
    except Exception:
        logger.warning("Failed to append job event (non-fatal)", exc_info=True)
    with _event_written:
        _event_count += 1
        _event_written.notify_all()


def _set_status(job_id: str, status: str, **fields) -> None:
    # Free the exclusive slot the instant a job goes terminal (C5): the partial
    # unique index only counts active:true rows, so clearing it here lets the next
    # exclusive submit of the same (project_id, type) proceed.
    if status in TERMINAL_STATES:
        fields.setdefault("active", False)
    db.db[JOBS].update_one({"_id": job_id}, {"$set": {"status": status, **fields}})
    _append_event(job_id, "status", {"status": status})


# The only NON-terminal job statuses ever written: "queued" at insert
# (submit_job) and "running" via _set_status. A closed, index-eligible vocabulary
# — an ``$in`` over it hits the status index, unlike a ``$nin`` over the terminal
# set (which can't). See TERMINAL_STATES for the other end.
NON_TERMINAL_JOB_STATES = ["queued", "running"]


def reap_orphaned_jobs() -> int:
    """Mark every non-terminal job failed at BOOT. Job threads are daemon threads
    (submit_job) — none survive a restart, so at startup any queued/running row is
    definitionally an orphan. Frees the exclusive `active` slot so a stale row can
    never wedge a guard.

    Two-step (F17): resolve the target ids first, then update, then append a
    terminal ``status`` event per reaped id — so a client tailing an orphaned
    job's SSE stream still sees its terminal transition instead of hanging. The
    id-scoped update re-asserts the non-terminal filter, and the second call finds
    no ids (all now terminal) → returns 0 and emits nothing, keeping it idempotent.
    """
    ids = [j["_id"] for j in db.db[JOBS].find(
        {"status": {"$in": NON_TERMINAL_JOB_STATES}}, {"_id": 1})]
    if not ids:
        return 0
    result = db.db[JOBS].update_many(
        {"_id": {"$in": ids}, "status": {"$in": NON_TERMINAL_JOB_STATES}},
        {"$set": {"status": "failed", "active": False, "finished_at": _now(),
                  "error": f"{ORPHANED_ERROR_PREFIX} its worker thread vanished "
                           "(server restart?)"}})
    for job_id in ids:
        _append_event(job_id, "status", {"status": "failed"})
    return result.modified_count


def submit_job(
    job_type: str,
    target: Callable[[JobContext], Optional[Dict[str, Any]]],
    project_id: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
    exclusive: bool = False,
) -> str:
    """Persist a job and run ``target(ctx)`` on a daemon thread.

    The target's return value is stored as ``result``; raising marks the job
    ``failed`` with the error message.

    ``exclusive`` (C5): the job is inserted with ``active: True`` under a partial
    UNIQUE index on ``(project_id, type)`` where ``active:true``, so a concurrent
    same-type job (e.g. a double-clicked riff that slipped past the check-then-act
    guard) fails the insert with a ``DuplicateKeyError`` → :class:`JobInFlightError`
    carrying the in-flight job's id. The slot is freed when the job goes terminal
    (``_set_status``) or is reaped as an orphan (``has_running_job``).
    """
    job_id = uuid.uuid4().hex
    doc: Dict[str, Any] = {
        "_id": job_id,
        "type": job_type,
        "project_id": project_id,
        "params": params or {},
        "status": "queued",
        "created_at": _now(),
        "started_at": None,
        "finished_at": None,
        "result": None,
        "error": None,
    }
    # Registered before the row exists, so a visible job is always cancelable.
    cancel_flag = threading.Event()
    _live_jobs[job_id] = cancel_flag
    if exclusive:
        ensure_index(db.db, ACTIVE_JOB_INDEX)
        doc["active"] = True
        try:
            db.db[JOBS].insert_one(doc)
        except DuplicateKeyError:
            _live_jobs.pop(job_id, None)
            running = _active_job_id(project_id, job_type)
            raise JobInFlightError(running or job_id)
    else:
        db.db[JOBS].insert_one(doc)

    def run():
        ctx = JobContext(job_id)
        cancellation.bind(cancel_flag)
        try:
            cancellation.raise_if_canceled()
            _set_status(job_id, "running", started_at=_now())
            result = target(ctx)
            db.db[JOBS].update_one(
                {"_id": job_id},
                {"$set": {"result": result, "finished_at": _now()}},
            )
            _set_status(job_id, "done")
        except JobCanceled:
            logger.info("Job %s (%s) canceled by the writer", job_id, job_type)
            _set_status(job_id, "canceled", finished_at=_now())
        except Exception as exc:
            logger.error("Job %s (%s) failed: %s", job_id, job_type, exc, exc_info=True)
            # The served ``error`` field is surfaced verbatim in the UI (ReviewRail
            # / JobTray), so it must never carry a raw provider/SDK string — the
            # raw exception is logged above; the writer sees a human sentence (P1).
            db.db[JOBS].update_one(
                {"_id": job_id},
                {"$set": {"error": to_user_message(exc), "finished_at": _now()}},
            )
            _set_status(job_id, "failed")
        finally:
            _live_jobs.pop(job_id, None)

    threading.Thread(target=run, name=f"job-{job_type}-{job_id[:8]}", daemon=True).start()
    return job_id


# A queued/running ``table.turn`` job older than this is treated as an orphan:
# its worker thread died on a server reload/crash and can never reach a terminal
# state. Generous enough that a normal two-call "both" turn always finishes well
# inside it. (One-turn-in-flight guard, GW3 P2.)
TABLE_JOB_ORPHAN_SECONDS = 600


def _active_job_id(project_id: Optional[str], job_type: str) -> Optional[str]:
    """The id of the currently-``active`` exclusive job of this (project, type),
    if any — the DuplicateKey loser reports it so the caller can 409/re-attach."""
    doc = db.db[JOBS].find_one(
        {"project_id": project_id, "type": job_type, "active": True}, {"_id": 1})
    return doc["_id"] if doc else None


def has_running_job(project_id: str, job_type: str,
                    extra_filter: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The id of the project's in-flight job of ``job_type``, or ``None``.

    Generalized from the table.turn guard (P3 review E/G): backs the desk's
    one-in-flight guards (``table.turn``, ``table.post_accept`` coalescing, and
    table-sourced ``review`` jobs). ``extra_filter`` merges extra query terms
    (e.g. ``{"params.source": "table"}``). Self-heal mirrors
    :func:`review_service.has_running_review`, but time-based: these jobs ARE
    their own rows (no second-layer status to poll), so staleness is the only
    orphan signal — a queued/running job older than
    :data:`TABLE_JOB_ORPHAN_SECONDS` is marked failed here and does NOT count,
    so a stale row from a dead server can never wedge a guard forever.

    NOTE: a boot reaper (:func:`reap_orphaned_jobs`, run from ``main.lifespan``)
    now fails every non-terminal row at startup, so a freshly-restarted server
    never shows stale-running ghosts. This lazy, per-check self-heal remains as a
    second line of defense for orphans created MID-SESSION (a job whose thread
    died without a restart) — it unwedges the table between boots.
    """
    from app.services.time_utils import age_exceeds

    query: Dict[str, Any] = {
        "project_id": project_id,
        "type": job_type,
        "status": {"$nin": list(TERMINAL_STATES)},
    }
    if extra_filter:
        query.update(extra_filter)
    for job in db.db[JOBS].find(query):
        ts = job.get("started_at") or job.get("created_at")
        if ts is not None and age_exceeds(ts, TABLE_JOB_ORPHAN_SECONDS):
            # Conditional reap: only fail it while it is STILL non-terminal, so a
            # job that finished between our read and this write is never clobbered.
            #
            # VISIBILITY (F2): unlike the BOOT reaper, this age-based heal has NO
            # thread-liveness signal — >600s of silence is the only orphan cue, and
            # a legitimately-slow job looks identical to a dead one. So its error
            # must NOT carry ORPHANED_ERROR_PREFIX: the JobTray auto-clears
            # orphaned-prefixed ghosts, and silently hiding a real slow-job failure
            # would be dead air. The boot reaper CAN use the prefix because its
            # orphans are definitional (daemon threads never survive a restart).
            db.db[JOBS].update_one(
                {"_id": job["_id"], "status": {"$nin": list(TERMINAL_STATES)}},
                {"$set": {"status": "failed", "finished_at": _now(),
                          # free the exclusive slot (C5) so a stale active row from
                          # a dead server can never wedge the one-active guard.
                          "active": False,
                          "error": "timed out: no progress for 10+ minutes — the "
                                   "job was marked failed. Try again."}},
            )
            _append_event(job["_id"], "status", {"status": "failed"})
            continue
        return job["_id"]
    return None


def has_running_table_job(project_id: str) -> Optional[str]:
    """The id of the project's in-flight ``table.turn`` job, or ``None`` — the
    one-turn-in-flight guard on POST /turns and /reply (see
    :func:`has_running_job` for the self-heal semantics)."""
    return has_running_job(project_id, "table.turn")


def cancel_job(job_id: str) -> Optional[Dict[str, Any]]:
    """Ask a job to stop. Returns its row afterwards, or ``None`` if unknown.

    Cooperative: a live worker stops at its next check (every streamed chunk,
    before each AI call, and while a CLI call runs), so the row stays
    ``running`` with ``cancel_requested``
    until it does. A job that finishes first stays ``done``. A row with no live
    worker has nothing to wait for and is canceled here.
    """
    db.db[JOBS].update_one(
        {"_id": job_id, "status": {"$in": NON_TERMINAL_JOB_STATES}},
        {"$set": {"cancel_requested": True}})
    flag = _live_jobs.get(job_id)
    if flag is not None:
        flag.set()
    else:
        orphan = db.db[JOBS].update_one(
            {"_id": job_id, "status": {"$in": NON_TERMINAL_JOB_STATES}},
            {"$set": {"status": "canceled", "active": False, "finished_at": _now()}})
        if orphan.modified_count:
            _append_event(job_id, "status", {"status": "canceled"})
    return get_job(job_id)


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    return db.db[JOBS].find_one({"_id": job_id})


def list_jobs(
    project_id: Optional[str] = None,
    job_type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Newest-first (``created_at`` descending) jobs, optionally filtered by
    project, type, and status. Filters are pushed into the Mongo query; the full
    document (including ``result``) is returned — the frontend reads
    ``result.continuity`` off this endpoint."""
    query: Dict[str, Any] = {}
    if project_id:
        query["project_id"] = project_id
    if job_type:
        query["type"] = job_type
    if status:
        query["status"] = status
    return list(db.db[JOBS].find(query).sort("created_at", -1).limit(limit))


def get_events(job_id: str, after_seq: int = -1) -> List[Dict[str, Any]]:
    return list(
        db.db[EVENTS]
        .find({"job_id": job_id, "seq": {"$gt": after_seq}})
        .sort("seq", 1)
    )
