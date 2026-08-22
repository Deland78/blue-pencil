"""Shared unit-test fixtures.

Deliberately minimal: this holds ONLY fixtures the new GW3 "The Desk" table
tests share. The ~25 legacy test files keep their own local mongomock-swap
fixtures untouched — this file does NOT introduce an autouse/global swap that
could perturb them.
"""

import mongomock
import pytest

from app.core.database import db


# ---------------------------------------------------------------------------
# Shared table-pipeline fakes (GW3 Phase 2, Group M)
#
# The scripted provider/ctx/response doubles the NEW desk tests use. Defined here
# once (test_table_pipeline.py imports them via ``from .conftest import ...``) so
# the desk suite shares ONE set; the older test files keep their own local copies
# (accepted residual — not worth churning stable files).
# ---------------------------------------------------------------------------


class FakeCtx:
    """A JobContext double: records emitted SSE events for assertions."""

    def __init__(self, job_id="job1"):
        self.job_id = job_id
        self.events = []

    def emit(self, kind, data=None):
        self.events.append((kind, data or {}))

    def kinds(self):
        return [k for k, _ in self.events]

    def of_kind(self, kind):
        return [d for k, d in self.events if k == kind]

    def turn_events(self):
        return [d for k, d in self.events if k == "turn"]


class FakeResp:
    """A provider response double."""

    def __init__(self, content="", is_error=False, ledger_entry_id=None, deltas=None):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = ledger_entry_id
        self.deltas = deltas or []


class FakeProvider:
    """Pops a scripted FakeResp per chat() call; records call kwargs.

    ``on_call`` (optional) runs as a SIDE EFFECT after replaying deltas and
    before returning — used to simulate an author interjection landing mid-turn.
    """

    def __init__(self, scripts, on_call=None):
        self.scripts = list(scripts)
        self.calls = []
        self.on_call = on_call

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, **kwargs):
        idx = len(self.calls)
        self.calls.append({
            "prompt": prompt, "system_prompt": system_prompt, "workflow": workflow,
            "project_id": project_id, "job_id": job_id,
            "allowed_tools": kwargs.get("allowed_tools", "MISSING"),
            "max_turns": kwargs.get("max_turns", "MISSING"),
            # GW3.2 Component 1b: the cached per-project substrate. Defaults to
            # None (NOT a truthy sentinel) so a failing-first wiring assertion
            # (`assert call["cache_prefix"]`) fails before the call site threads it.
            "cache_prefix": kwargs.get("cache_prefix"),
        })
        resp = self.scripts.pop(0)
        if on_delta and resp.deltas:
            for d in resp.deltas:
                on_delta(d)
        if self.on_call is not None:
            self.on_call(idx)
        return resp


@pytest.fixture()
def fake_provider():
    """The scripted :class:`FakeProvider` class (call it with a list of FakeResp)."""
    return FakeProvider


@pytest.fixture()
def table_db():
    """Point the global ``db`` at a fresh mongomock database for the table tests.

    NAMED and NOT autouse — a test opts in by requesting ``table_db``, so this
    only applies to the desk tests (test_table_service.py / test_table_router.py)
    and never touches the wider unit suite. The unique (project_id, seq) index is
    registered here too so the DuplicateKeyError retry path is real under
    mongomock (mirrors database.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("table_test_db")
    db.db.table_turns.create_index([("project_id", 1), ("seq", 1)], unique=True)
    # Group A: the riff-pitches envelope is insert-or-get on a unique key.
    db.db.table_riff_envelopes.create_index(
        [("project_id", 1), ("root_seq", 1), ("segment", 1)], unique=True)
    # Group C5: one active exclusive job per (project_id, type) — a partial unique
    # index (mongomock 4.3 enforces partialFilterExpression).
    db.db.jobs.create_index(
        [("project_id", 1), ("type", 1)], unique=True,
        partialFilterExpression={"active": True},
        name="one_active_job_per_project_type")
    yield db.db
    db.client, db.db = original_client, original_db
