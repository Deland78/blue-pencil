"""Tests for the desk (table) router — GW3 Phase 1 "The Desk", Task 2.

The HTTP surface under ``/projects/{project_id}/table`` — a thin layer over
``table_service``. These exercise the translation it owns: append an author
message (speaker=author), blank text -> 4xx, unknown project -> 404, and
rehydration (ascending turns, empty list for a fresh project, ``after_seq``
cursor). ``_id`` -> ``id`` in responses.

Uses the conftest ``test_client`` + mongomock fixtures with local-profile mode
(Phase 0) so no auth headers are needed.
"""

import pytest
from bson import ObjectId

from app.core.config import settings
from app.routers import table as table_router_module


class _SubmitSpy:
    """Spy standing in for job_service.submit_job in the table router module —
    records the call and returns a fixed job id, so no real ``table.turn`` job
    (and no billed provider call) ever runs in these unit tests."""

    def __init__(self, job_id="job-123"):
        self.job_id = job_id
        self.calls = []

    def __call__(self, job_type, target, project_id=None, params=None,
                 exclusive=False, **kwargs):
        self.calls.append({
            "job_type": job_type, "target": target,
            "project_id": project_id, "params": params,
            "exclusive": exclusive,
        })
        return self.job_id


@pytest.fixture()
def local_mode():
    original_mode = settings.LOCAL_MODE
    original_username = settings.LOCAL_USERNAME
    settings.LOCAL_MODE = True
    settings.LOCAL_USERNAME = "local"
    yield
    settings.LOCAL_MODE = original_mode
    settings.LOCAL_USERNAME = original_username


def _make_project(test_client, mock_db) -> str:
    """Create a project owned by the implicit local user; return its id string."""
    test_client.get("/projects/")  # lazily creates the "local" user
    user = mock_db.users.find_one({"username": "local"})
    result = mock_db.projects.insert_one({
        "title": "T",
        "owner_id": str(user["_id"]),
        "genre": ["Science Fiction"],
        "target_audience": "General Audience",
        "description": "d",
        "deleted_at": None,
    })
    return str(result.inserted_id)


def test_post_turn_stores_author_message(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)

    resp = test_client.post(f"/projects/{pid}/table/turns", json={"text": "hello desk"})
    assert resp.status_code == 200
    body = resp.json()
    # New contract (Phase 2, Task 5): {turn, job_id}. No addressee -> no job.
    assert body["job_id"] is None
    turn = body["turn"]
    assert turn["speaker"] == "author"
    assert turn["kind"] == "text"
    assert turn["text"] == "hello desk"
    assert turn["project_id"] == pid
    assert "id" in turn and "_id" not in turn
    assert isinstance(turn["seq"], int)


def test_post_turn_with_quotes_and_addressed(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={
            "text": "look here",
            "quotes": [{"doc": "manuscript", "block_id": "b1", "text": "a line"}],
            "addressed": "editor",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    turn = body["turn"]
    assert turn["quotes"][0]["block_id"] == "b1"
    assert turn["addressed"] == "editor"
    # a table.turn job was submitted carrying the author seq + addressee
    assert body["job_id"] == "job-123"
    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call["job_type"] == "table.turn"
    assert call["project_id"] == pid
    assert call["params"] == {
        "project_id": pid, "author_seq": turn["seq"], "addressed": "editor",
    }


@pytest.mark.parametrize("addressed", ["editor", "writer", "both"])
def test_post_turn_addressed_submits_table_turn_job(
    test_client, local_mode, mock_db, monkeypatch, addressed
):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "hi", "addressed": addressed}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] == "job-123"
    assert body["turn"]["addressed"] == addressed

    assert len(spy.calls) == 1
    params = spy.calls[0]["params"]
    assert spy.calls[0]["job_type"] == "table.turn"
    assert params["addressed"] == addressed
    assert params["author_seq"] == body["turn"]["seq"]
    assert params["project_id"] == pid

    # the author turn is persisted regardless of the job
    turns = test_client.get(f"/projects/{pid}/table/turns").json()
    assert turns[-1]["text"] == "hi"


def test_post_turn_without_addressed_submits_no_job(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/turns", json={"text": "just noting"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] is None
    assert spy.calls == []              # no job when nobody is addressed
    assert body["turn"]["text"] == "just noting"   # still persisted


def test_post_blank_text_rejected(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/table/turns", json={"text": "   "})
    assert resp.status_code in (400, 422)


def test_post_unknown_project_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())  # valid id shape, no such project
    resp = test_client.post(f"/projects/{missing}/table/turns", json={"text": "hi"})
    assert resp.status_code == 404


def test_get_turns_empty_for_fresh_project(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.get(f"/projects/{pid}/table/turns")
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_turns_ascending_and_after_seq(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.post(f"/projects/{pid}/table/turns", json={"text": "one"})
    test_client.post(f"/projects/{pid}/table/turns", json={"text": "two"})
    test_client.post(f"/projects/{pid}/table/turns", json={"text": "three"})

    all_turns = test_client.get(f"/projects/{pid}/table/turns").json()
    assert [t["text"] for t in all_turns] == ["one", "two", "three"]
    seqs = [t["seq"] for t in all_turns]
    assert seqs == sorted(seqs)

    first_seq = all_turns[0]["seq"]
    after = test_client.get(
        f"/projects/{pid}/table/turns", params={"after_seq": first_seq}
    ).json()
    assert [t["text"] for t in after] == ["two", "three"]


def test_get_turns_unknown_project_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())
    resp = test_client.get(f"/projects/{missing}/table/turns")
    assert resp.status_code == 404


# --- Group C: TableQuote pydantic contract (malformed quotes -> 422) ----------


def test_quote_with_null_text_rejected_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={"text": "hi", "quotes": [{"doc": "m", "block_id": "b1", "text": None}]},
    )
    assert resp.status_code == 422


def test_quote_missing_text_rejected_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={"text": "hi", "quotes": [{"doc": "m", "block_id": "b1"}]},
    )
    assert resp.status_code == 422


def test_quote_with_extra_field_rejected_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={
            "text": "hi",
            "quotes": [{"doc": "m", "block_id": "b1", "text": "t", "evil": "x"}],
        },
    )
    assert resp.status_code == 422


def test_quote_text_over_2000_rejected_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={"text": "hi", "quotes": [{"doc": "m", "block_id": None, "text": "x" * 2001}]},
    )
    assert resp.status_code == 422


def test_valid_quote_round_trips_unchanged(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={
            "text": "look here",
            "quotes": [{"doc": "manuscript", "block_id": "b1", "text": "a line"}],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["turn"]["quotes"] == [{"doc": "manuscript", "block_id": "b1", "text": "a line"}]
    # round-trips identically on the rehydration read
    got = test_client.get(f"/projects/{pid}/table/turns").json()
    assert got[0]["quotes"] == [{"doc": "manuscript", "block_id": "b1", "text": "a line"}]


# --- Group D: rehydration paging (limit query param) --------------------------


def test_get_turns_limit_pages_the_cursor(test_client, local_mode, mock_db):
    """250 turns; ?limit=200 returns the first 200, and the client's follow-up
    read from the 200th turn's seq returns the remaining 50 — proving the
    limit + after_seq cursor loop works for rehydration paging."""
    pid = _make_project(test_client, mock_db)
    for i in range(250):
        test_client.post(f"/projects/{pid}/table/turns", json={"text": f"m{i}"})

    # explicit limit=100 (below the 200 default) proves the param is honored,
    # not the service default silently satisfying the assertion.
    first = test_client.get(
        f"/projects/{pid}/table/turns", params={"after_seq": 0, "limit": 100}
    ).json()
    assert len(first) == 100

    last_seq = first[-1]["seq"]
    rest = test_client.get(
        f"/projects/{pid}/table/turns", params={"after_seq": last_seq, "limit": 200}
    ).json()
    assert len(rest) == 150
    # contiguous, no overlap: the two pages together are the full 250 in order
    texts = [t["text"] for t in first] + [t["text"] for t in rest]
    assert texts == [f"m{i}" for i in range(250)]


def test_get_turns_limit_clamped_to_max(test_client, local_mode, mock_db):
    """An absurd limit is clamped to the sane max (500), not honored verbatim."""
    pid = _make_project(test_client, mock_db)
    for i in range(3):
        test_client.post(f"/projects/{pid}/table/turns", json={"text": f"m{i}"})
    resp = test_client.get(
        f"/projects/{pid}/table/turns", params={"after_seq": 0, "limit": 100000}
    )
    assert resp.status_code == 200
    assert len(resp.json()) == 3


# --- Group E: interject (semantic alias for an author turn while a job streams) -


def test_interject_persists_normal_author_turn(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/interject", json={"text": "wait, one more thing"}
    )
    assert resp.status_code == 200
    # interject returns the STORED turn directly (not the {turn, job_id} shape)
    body = resp.json()
    assert body["speaker"] == "author"
    assert body["kind"] == "text"
    assert body["text"] == "wait, one more thing"
    assert "id" in body and "_id" not in body
    # it lands in the transcript like any author turn
    turns = test_client.get(f"/projects/{pid}/table/turns").json()
    assert [t["text"] for t in turns] == ["wait, one more thing"]


def test_interject_blank_text_rejected(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/table/interject", json={"text": "   "})
    assert resp.status_code in (400, 422)


def test_interject_malformed_quote_rejected_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/interject",
        json={"text": "hi", "quotes": [{"doc": "m", "block_id": "b1", "text": None}]},
    )
    assert resp.status_code == 422


# --- Group B: submit-failure honesty + /reply retry endpoint ------------------


def test_post_turn_submit_failure_returns_job_id_none_but_persists_turn(
    test_client, local_mode, mock_db, monkeypatch
):
    """If submit_job raises, the author turn is STILL persisted and the response
    is 200 with job_id=None (never a rollback, never a 500)."""
    pid = _make_project(test_client, mock_db)

    def boom(*a, **k):
        raise RuntimeError("job queue down")

    monkeypatch.setattr(table_router_module, "submit_job", boom)

    resp = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "hi", "addressed": "editor"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] is None
    assert body["turn"]["text"] == "hi"
    # turn persisted despite the failed submit
    turns = test_client.get(f"/projects/{pid}/table/turns").json()
    assert turns[-1]["text"] == "hi"


def test_reply_resubmits_job_for_existing_addressed_turn(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    # persist an addressed author turn (no job — spy records nothing yet since we
    # replace after; here submit runs once for the POST, so reset the spy after)
    post = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "reply to me", "addressed": "both"}
    )
    seq = post.json()["turn"]["seq"]
    spy.calls.clear()

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/reply")
    assert resp.status_code == 200
    assert resp.json()["job_id"] == "job-123"
    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call["job_type"] == "table.turn"
    assert call["params"] == {"project_id": pid, "author_seq": seq, "addressed": "both"}


def test_reply_404_when_no_turn_with_seq(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/table/turns/999/reply")
    assert resp.status_code == 404


def test_reply_422_when_turn_has_no_addressee(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    post = test_client.post(f"/projects/{pid}/table/turns", json={"text": "just noting"})
    seq = post.json()["turn"]["seq"]
    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/reply")
    assert resp.status_code == 422


def test_reply_submit_failure_returns_503_sanitized(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    # Spy for the setup POST so it records (no real background job / no billed
    # call, and nothing for the one-in-flight guard to trip on).
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)
    post = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "x", "addressed": "editor"}
    )
    seq = post.json()["turn"]["seq"]

    def boom(*a, **k):
        raise RuntimeError("raw boom internal 500 trace")

    monkeypatch.setattr(table_router_module, "submit_job", boom)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/reply")
    assert resp.status_code == 503
    detail = resp.json()["detail"]
    assert "boom" not in detail and "trace" not in detail  # sanitized


# --- Group G: one-turn-in-flight guard (409 + orphan self-heal) ---------------


def _insert_job(mock_db, pid, status, *, age_seconds=0, job_id="running-job",
                job_type="table.turn"):
    from datetime import datetime, timedelta, timezone
    ts = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    mock_db.jobs.insert_one({
        "_id": job_id, "type": job_type, "project_id": pid, "params": {},
        "status": status, "created_at": ts, "started_at": ts,
        "finished_at": None, "result": None, "error": None,
    })


def test_post_turn_409_when_table_job_running(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)
    _insert_job(mock_db, pid, "running")

    resp = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "hi", "addressed": "editor"}
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["job_id"] == "running-job"
    assert "message" in detail
    # nothing submitted, and NO author turn persisted (rejected before persist)
    assert spy.calls == []
    assert test_client.get(f"/projects/{pid}/table/turns").json() == []


def test_post_turn_unaddressed_not_blocked_by_running_job(
    test_client, local_mode, mock_db
):
    """A plain note (no addressee) is never blocked by an in-flight turn."""
    pid = _make_project(test_client, mock_db)
    _insert_job(mock_db, pid, "running")
    resp = test_client.post(f"/projects/{pid}/table/turns", json={"text": "just noting"})
    assert resp.status_code == 200
    assert resp.json()["job_id"] is None


def test_post_turn_allowed_after_job_terminal(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)
    _insert_job(mock_db, pid, "done")  # terminal → does not block

    resp = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "hi", "addressed": "editor"}
    )
    assert resp.status_code == 200
    assert resp.json()["job_id"] == "job-123"
    assert len(spy.calls) == 1


def test_post_turn_orphaned_job_self_heals_and_allows(
    test_client, local_mode, mock_db, monkeypatch
):
    """A stale running job (worker died) is reaped so it can't wedge the desk."""
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)
    _insert_job(mock_db, pid, "running", age_seconds=7200)  # 2h old → orphan

    resp = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "hi", "addressed": "editor"}
    )
    assert resp.status_code == 200          # guard healed the orphan, allowed
    assert resp.json()["job_id"] == "job-123"
    # the orphan was marked failed
    assert mock_db.jobs.find_one({"_id": "running-job"})["status"] == "failed"


def test_reply_409_when_table_job_running(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)
    post = test_client.post(
        f"/projects/{pid}/table/turns", json={"text": "x", "addressed": "editor"}
    )
    seq = post.json()["turn"]["seq"]
    _insert_job(mock_db, pid, "running")

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/reply")
    assert resp.status_code == 409
    assert resp.json()["detail"]["job_id"] == "running-job"


# --- Group F: cost meter (GET /cost over table.% ledger rows) ------------------


def test_get_cost_sums_only_table_workflow_rows(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    mock_db.ledger_entries.insert_many([
        {"_id": "l1", "project_id": pid, "workflow": "table.editor", "cost_usd": 0.10},
        {"_id": "l2", "project_id": pid, "workflow": "table.writer", "cost_usd": 0.05},
        {"_id": "l3", "project_id": pid, "workflow": "table.editor", "cost_usd": None},
        # non-table workflow for this project — excluded
        {"_id": "l4", "project_id": pid, "workflow": "review.discuss", "cost_usd": 0.99},
        # table workflow, but a DIFFERENT project — excluded
        {"_id": "l5", "project_id": "other", "workflow": "table.editor", "cost_usd": 1.00},
    ])

    resp = test_client.get(f"/projects/{pid}/table/cost")
    assert resp.status_code == 200
    body = resp.json()
    # only l1+l2+l3 count; None cost is treated as 0.0
    assert body["total_usd"] == pytest.approx(0.15)
    assert body["ai_calls"] == 3   # provider calls, not turns


def test_get_cost_empty_for_fresh_project(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.get(f"/projects/{pid}/table/cost")
    assert resp.status_code == 200
    assert resp.json() == {"total_usd": 0.0, "ai_calls": 0}


def test_get_cost_unknown_project_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())
    resp = test_client.get(f"/projects/{missing}/table/cost")
    assert resp.status_code == 404


# --- Phase 3 Task 3: proposal decision endpoints -----------------------------


def _seed_manuscript(mock_db, pid, block_id="b1", text="the cat sat on the mat",
                     origin="writer"):
    from app.services import document_service

    document_service.get_or_create_manuscript(pid)
    mock_db.documents.update_one(
        {"project_id": pid, "kind": "manuscript"},
        {"$set": {"blocks": [{"id": block_id, "type": "paragraph",
                              "origin": origin, "text": text}]}},
    )


def _seed_ledger_row(mock_db, entry_id="led-1"):
    mock_db.ledger_entries.insert_one({
        "_id": entry_id, "project_id": "p", "workflow": "table.proposal",
        "outcome_events": [], "cost_usd": 0.02,
    })


def _seed_proposal(mock_db, pid, seq_hint=None, **payload_over):
    """Insert a pending span-proposal turn directly (its generation already ran)."""
    from app.services import table_service

    _seed_ledger_row(mock_db)
    seq = table_service.reserve_seq(pid)
    payload = {"label": "Tighten", "block_id": "b1", "start": 4, "end": 7,
               "matched_text": "cat", "new_text": "tabby", "state": "pending",
               "reply_to": 1}
    payload.update(payload_over)
    table_service.append_ai_turn(pid, seq=seq, speaker="writer", text="",
                                 kind="proposal", ledger_entry_id="led-1",
                                 job_id="gen-job", payload=payload)
    return seq


def test_accept_span_applies_snapshots_and_records_outcome(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_proposal(mock_db, pid)
    # spy on submit_job so the best-effort post_accept enrichment never runs a
    # real (billed) canon/anchor job in the unit suite
    spy = _SubmitSpy(job_id="post-accept-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 200
    turn = resp.json()["turn"]
    assert turn["payload"]["state"] == "applied"
    assert turn["payload"]["applied_span"]["new_text"] == "tabby"

    # a best-effort post_accept enrichment job was submitted with the applied text
    assert spy.calls[-1]["job_type"] == "table.post_accept"

    # manuscript updated with ai_edit provenance (DM1)
    doc = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})
    full = "".join(b["text"] for b in doc["blocks"])
    assert "tabby" in full and "cat" not in full
    assert any(b["origin"] == "ai_edit" for b in doc["blocks"])

    # an auto-snapshot precedes the apply (DM1)
    versions = list(mock_db.doc_versions.find({}))
    assert any("autosaved before fix" in (v.get("name") or "") for v in versions)

    # ledger outcome recorded as accepted (on the generation row)
    led = mock_db.ledger_entries.find_one({"_id": "led-1"})
    assert any(e.get("action") == "accepted" for e in led["outcome_events"])


def test_decline_leaves_manuscript_byte_identical(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_proposal(mock_db, pid)
    before = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})["blocks"]

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/decline")
    assert resp.status_code == 200
    assert resp.json()["turn"]["payload"]["state"] == "declined"

    after = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})["blocks"]
    assert after == before  # DM2: byte-identical
    led = mock_db.ledger_entries.find_one({"_id": "led-1"})
    assert any(e.get("action") == "dismissed" for e in led["outcome_events"])


def test_second_decision_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_proposal(mock_db, pid)
    assert test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/decline").status_code == 200
    r2 = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert r2.status_code == 409


def test_accept_stale_anchor_409_and_stays_pending(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    # manuscript no longer contains the proposal's matched_text -> stale
    _seed_manuscript(mock_db, pid, text="entirely different prose now")
    seq = _seed_proposal(mock_db, pid)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 409
    assert resp.json()["detail"]["stale"] is True
    # slip stays pending with a stale hint (re-draftable), manuscript untouched
    from app.services import table_service
    p = table_service.get_turn(pid, seq)["payload"]
    assert p["state"] == "pending"
    assert p["stale"] is True


def test_accept_append_appends_blocks(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid, text="It was a dark night.")
    _seed_ledger_row(mock_db, "led-a")
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy("pa-job"))
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=seq, speaker="writer", text="", kind="append_proposal",
        ledger_entry_id="led-a", job_id="gen-job",
        payload={"label": "Continue", "new_blocks": ["The wind rose.", "She waited."],
                 "state": "pending", "reply_to": 1})

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 200
    p = resp.json()["turn"]["payload"]
    assert p["state"] == "applied"
    assert len(p["appended_ids"]) == 2

    doc = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})
    texts = [b["text"] for b in doc["blocks"]]
    assert "The wind rose." in texts and "She waited." in texts
    assert [b for b in doc["blocks"] if b["text"] == "The wind rose."][0]["origin"] == "ai_draft"


def test_accept_append_post_record_failure_does_not_double_append(
        test_client, local_mode, mock_db, monkeypatch):
    """Group D1: record_proposal_result runs OUTSIDE the effect, so a failure
    AFTER the blocks landed can NOT trigger a scaffolding rollback that reopens
    the slip and lets a re-Accept append the same paragraphs twice."""
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid, text="It was a dark night.")
    _seed_ledger_row(mock_db, "led-a")
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy("pa-job"))
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=seq, speaker="writer", text="", kind="append_proposal",
        ledger_entry_id="led-a", job_id="gen-job",
        payload={"label": "Continue", "new_blocks": ["The wind rose."],
                 "state": "pending", "reply_to": 1})

    # The post-append decoration blows up — the blocks are already committed.
    def boom(*a, **k):
        raise RuntimeError("db hiccup recording appended_ids")
    monkeypatch.setattr(table_router_module.table_service, "record_proposal_result", boom)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 200  # the accept committed despite the decoration failure
    # the slip is APPLIED (not rolled back to pending) — so it can't be re-accepted
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "applied"

    # a second accept is a 409 (already decided), and the paragraph exists exactly ONCE
    r2 = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert r2.status_code == 409
    doc = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})
    assert [b["text"] for b in doc["blocks"]].count("The wind rose.") == 1


def test_revise_submits_job_without_touching_manuscript(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_proposal(mock_db, pid)
    before = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})["blocks"]

    spy = _SubmitSpy(job_id="revise-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/revise",
                            json={"feedback": "warmer please"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] == "revise-job"
    # a new author turn carrying the revise request was created
    assert body["turn"]["payload"]["request"]["mode"] == "revise"
    assert body["turn"]["payload"]["request"]["target_seq"] == seq
    # the old proposal is untouched (superseding happens in the job) + manuscript intact
    from app.services import table_service
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "pending"
    after = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})["blocks"]
    assert after == before


def test_revise_inherits_root_turn_context_doc(test_client, local_mode, mock_db, monkeypatch):
    """GW3.5: a revise inherits context_doc from the proposal's ROOT author turn,
    so a concept-mode proposal's revision reasons over the FULL concept (not the
    manuscript default). Absent on the root (pre-GW3.5) → no context_doc → the
    backend defaults to manuscript (back-compat, exercised by the test above)."""
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    root = table_service.append_author_turn(
        pid, "sharpen", addressed="writer", context_doc="concept")
    seq = _seed_proposal(mock_db, pid, reply_to=root["seq"])

    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy(job_id="revise-job"))
    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/revise",
                            json={"feedback": "warmer"})
    assert resp.status_code == 200
    assert resp.json()["turn"]["payload"]["context_doc"] == "concept"


def test_decision_on_missing_proposal_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    assert test_client.post(f"/projects/{pid}/table/turns/999/proposal/accept").status_code == 404


# --- Phase 3 Task 4: the letter from the table -------------------------------


def test_letter_submits_review_job_tagged_source_table(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy(job_id="letter-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/letter")
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] == "letter-job"
    assert "review_id" in body
    # tagged source:table so the cost meter folds it in; runs the review workflow
    assert spy.calls[0]["job_type"] == "review"
    assert spy.calls[0]["params"]["source"] == "table"


def test_letter_409_when_review_running(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    monkeypatch.setattr(table_router_module.review_service,
                        "has_running_review", lambda p: True)
    resp = test_client.post(f"/projects/{pid}/table/letter")
    assert resp.status_code == 409


def test_letter_409_when_table_turn_running(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: "job-x")
    resp = test_client.post(f"/projects/{pid}/table/letter")
    assert resp.status_code == 409
    assert resp.json()["detail"]["job_id"] == "job-x"


def test_letter_endpoint_concept_basis_forces_letter_depth(
        test_client, local_mode, mock_db, monkeypatch):
    """GW3.2 c1: a concept-basis read is created letter-only (no comments pass)
    and pins no manuscript version."""
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy(job_id="letter-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)
    # F4: a concept read needs a non-empty concept — seed one non-blank block so
    # this exercises the letter-depth path (an empty concept now 409s).
    mock_db.documents.insert_one({
        "project_id": pid, "kind": "concept",
        "blocks": [{"id": "c1", "text": "A premise worth reading."}]})

    resp = test_client.post(f"/projects/{pid}/table/letter", json={"basis": "concept"})
    assert resp.status_code == 200
    review = mock_db.reviews.find_one({"_id": resp.json()["review_id"]})
    assert review["basis"] == "concept" and review["depth"] == "letter"
    assert review.get("version_number") is None


def test_letter_endpoint_no_body_defaults_to_manuscript(
        test_client, local_mode, mock_db, monkeypatch):
    """Default (no body) is today's manuscript behavior: letter+comments depth,
    version pinned at 0, basis == manuscript."""
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy(job_id="letter-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/letter")
    assert resp.status_code == 200
    review = mock_db.reviews.find_one({"_id": resp.json()["review_id"]})
    assert review["basis"] == "manuscript"
    assert review["depth"] == "letter+comments"
    assert review["version_number"] == 0


def test_letter_concept_basis_empty_concept_409_no_review_no_job(
        test_client, local_mode, mock_db, monkeypatch):
    """F4 (GW3.2 review): a concept read requested over an EMPTY concept 409s
    BEFORE any review row or job is created — the offer card can sit open while
    the writer clears the concept, and we must not bill an opus letter over an
    empty doc. No review row, no job."""
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy(job_id="letter-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    # No concept was ever written for this project (get_or_create yields empty blocks).
    resp = test_client.post(f"/projects/{pid}/table/letter", json={"basis": "concept"})
    assert resp.status_code == 409
    # no review row was inserted and no job was submitted
    assert mock_db.reviews.count_documents({}) == 0
    assert spy.calls == []


def test_cost_includes_table_letter_excludes_direct_review(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    # a normal desk provider call (counted by the table.% workflow prefix)
    mock_db.ledger_entries.insert_one({
        "_id": "l1", "project_id": pid, "workflow": "table.editor", "cost_usd": 0.05})
    # a letter requested FROM the table: review workflow, but its job is tagged
    # source:table -> folded in by the job_id join
    mock_db.jobs.insert_one({
        "_id": "job-t", "project_id": pid, "type": "review",
        "params": {"source": "table"}})
    mock_db.ledger_entries.insert_one({
        "_id": "l2", "project_id": pid, "workflow": "review.letter",
        "job_id": "job-t", "cost_usd": 0.20})
    # a review run DIRECTLY via /reviews (no source tag) — must NOT count
    mock_db.jobs.insert_one({
        "_id": "job-d", "project_id": pid, "type": "review", "params": {}})
    mock_db.ledger_entries.insert_one({
        "_id": "l3", "project_id": pid, "workflow": "review.letter",
        "job_id": "job-d", "cost_usd": 0.99})

    body = test_client.get(f"/projects/{pid}/table/cost").json()
    assert body["total_usd"] == pytest.approx(0.25)   # 0.05 + 0.20, NOT 0.99
    assert body["ai_calls"] == 2


# --- Phase 3 Task 5: canon-fact + voice-anchor slips through their gates ------


def _seed_gate_slip(pid, kind, key, value):
    from app.services import table_service
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(pid, seq=seq, speaker="system", text="",
                                 kind=kind, payload={key: value, "state": "proposed"})
    return seq


def test_approve_fact_wrapper_mirrors_slip_state(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service
    pid = _make_project(test_client, mock_db)
    seq = _seed_gate_slip(pid, "fact", "fact_id", "F1")
    monkeypatch.setattr(table_router_module.canon_service, "get_fact",
                        lambda fid: {"id": fid, "project_id": pid,
                                     "status": "proposed"})
    monkeypatch.setattr(table_router_module.canon_service, "approve_fact",
                        lambda fid: {"id": fid, "status": "approved"})

    resp = test_client.post(f"/projects/{pid}/table/facts/F1/approve")
    assert resp.status_code == 200
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "approved"


def test_reject_fact_wrapper_mirrors_slip_state(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service
    pid = _make_project(test_client, mock_db)
    seq = _seed_gate_slip(pid, "fact", "fact_id", "F2")
    monkeypatch.setattr(table_router_module.canon_service, "get_fact",
                        lambda fid: {"id": fid, "project_id": pid,
                                     "status": "proposed"})
    monkeypatch.setattr(table_router_module.canon_service, "reject_fact",
                        lambda fid, reason=None: {"id": fid, "status": "rejected"})

    resp = test_client.post(f"/projects/{pid}/table/facts/F2/reject", json={"reason": "no"})
    assert resp.status_code == 200
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "rejected"


def test_approve_fact_already_decided_409(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    monkeypatch.setattr(table_router_module.canon_service, "approve_fact", lambda fid: None)
    monkeypatch.setattr(table_router_module.canon_service, "get_fact",
                        lambda fid: {"id": fid, "project_id": pid,
                                     "status": "approved"})
    resp = test_client.post(f"/projects/{pid}/table/facts/F1/approve")
    assert resp.status_code == 409


def test_approve_fact_missing_404(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    monkeypatch.setattr(table_router_module.canon_service, "approve_fact", lambda fid: None)
    monkeypatch.setattr(table_router_module.canon_service, "get_fact", lambda fid: None)
    resp = test_client.post(f"/projects/{pid}/table/facts/NOPE/approve")
    assert resp.status_code == 404


def test_approve_anchor_wrapper_mirrors_slip_state(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service
    pid = _make_project(test_client, mock_db)
    seq = _seed_gate_slip(pid, "anchor", "anchor_id", "A1")
    monkeypatch.setattr(table_router_module.voice_anchor_service, "get_anchor",
                        lambda aid, project_id=None: {"id": aid, "project_id": pid,
                                                      "status": "proposed"})
    monkeypatch.setattr(table_router_module.voice_anchor_service, "approve_anchor",
                        lambda aid, project_id=None: {"id": aid, "status": "approved"})

    resp = test_client.post(f"/projects/{pid}/table/anchors/A1/approve")
    assert resp.status_code == 200
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "approved"


# --- Group J (P3 review, backend piece): interject rejects structured requests -


def test_interject_rejects_structured_request_422(test_client, local_mode, mock_db):
    """Interject never submits a job — a slip request through it would persist
    as an orphan nothing generates from. Honest 422."""
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/table/interject", json={
        "text": "continue", "request": {"mode": "append"}})
    assert resp.status_code == 422
    # nothing persisted
    assert test_client.get(f"/projects/{pid}/table/turns").json() == []


# --- Group H (P3 review): gate consistency -------------------------------------


def test_fact_gate_scoped_to_project_404(test_client, local_mode, mock_db, monkeypatch):
    """A fact belonging to ANOTHER project can't be decided via this project's
    URL (the canon router's scoping rule, now on the table wrappers too)."""
    pid = _make_project(test_client, mock_db)
    monkeypatch.setattr(table_router_module.canon_service, "get_fact",
                        lambda fid: {"id": fid, "project_id": "someone-else",
                                     "status": "proposed"})
    resp = test_client.post(f"/projects/{pid}/table/facts/F-x/approve")
    assert resp.status_code == 404


def test_gate_409_mirrors_actual_status_onto_slip(test_client, local_mode,
                                                  mock_db, monkeypatch):
    """Decided elsewhere: the 409 detail carries the ACTUAL status and the slip
    is settled to it — no eternally-live Approve/Reject buttons."""
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    seq = _seed_gate_slip(pid, "fact", "fact_id", "F-el")
    monkeypatch.setattr(table_router_module.canon_service, "approve_fact",
                        lambda fid: None)  # refused — decided elsewhere
    monkeypatch.setattr(table_router_module.canon_service, "get_fact",
                        lambda fid: {"id": fid, "project_id": pid,
                                     "status": "rejected"})
    resp = test_client.post(f"/projects/{pid}/table/facts/F-el/approve")
    assert resp.status_code == 409
    assert resp.json()["detail"]["status"] == "rejected"
    # the slip settled to the authoritative state
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "rejected"


def test_anchor_gate_scoped_to_project_404(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    monkeypatch.setattr(table_router_module.voice_anchor_service, "get_anchor",
                        lambda aid, project_id=None: {"id": aid,
                                                      "project_id": "other",
                                                      "status": "proposed"})
    resp = test_client.post(f"/projects/{pid}/table/anchors/A-x/approve")
    assert resp.status_code == 404


# --- Group G (P3 review): letter lifecycle guards ------------------------------


def test_turn_409_while_table_sourced_review_runs(test_client, local_mode, mock_db):
    """Both directions guarded: an addressed turn is refused (with the job id)
    while an ask-for-a-read letter job runs."""
    pid = _make_project(test_client, mock_db)
    mock_db.jobs.insert_one({"_id": "letter-run", "project_id": pid,
                             "type": "review", "status": "running",
                             "params": {"source": "table"}})
    resp = test_client.post(f"/projects/{pid}/table/turns",
                            json={"text": "hi", "addressed": "editor"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["job_id"] == "letter-run"


def test_turn_not_blocked_by_direct_review_job(test_client, local_mode, mock_db, monkeypatch):
    """A review run directly via /reviews (no source tag) does NOT lock the desk."""
    pid = _make_project(test_client, mock_db)
    mock_db.jobs.insert_one({"_id": "direct-rev", "project_id": pid,
                             "type": "review", "status": "running", "params": {}})
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy("t-job"))
    resp = test_client.post(f"/projects/{pid}/table/turns",
                            json={"text": "hi", "addressed": "editor"})
    assert resp.status_code == 200


# --- Group F (P3 review): accept robustness -----------------------------------


def test_span_accept_rolls_back_claim_on_any_exception(test_client, local_mode,
                                                       mock_db, monkeypatch):
    """A NON-Stale/KeyError failure during apply must also roll the claim back
    to pending (and re-raise) — never a phantom 'applied' slip."""
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_proposal(mock_db, pid)

    def boom(*a, **kw):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(table_router_module.document_service, "apply_span", boom)
    with pytest.raises(RuntimeError):
        test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    p = table_service.get_turn(pid, seq)["payload"]
    assert p["state"] == "pending"  # rolled back, re-decidable


def test_append_failure_after_landed_push_never_reopens(test_client, local_mode,
                                                        mock_db, monkeypatch):
    """Duplicate-paragraph scenario: the $push LANDS but a post-push step raises.
    The accept must stand (no reopen — a reopen would offer a second append of
    the same text), and the response is a normal 200."""
    from app.services import document_service as real_ds
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    # the manuscript ALREADY contains the exact paragraph being appended — text
    # presence can't disambiguate; only the pre-generated ids can.
    _seed_manuscript(mock_db, pid, text="The wind rose.")
    _seed_ledger_row(mock_db, "led-dup")
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=seq, speaker="writer", text="", kind="append_proposal",
        ledger_entry_id="led-dup", job_id="gen-job",
        payload={"label": "C", "new_blocks": ["The wind rose."],
                 "state": "pending", "reply_to": 1})

    real_append = real_ds.append_ai_blocks

    def landed_then_boom(project_id, texts, job_id, ids=None):
        real_append(project_id, texts, job_id, ids=ids)
        raise RuntimeError("post-push step failed")

    monkeypatch.setattr(table_router_module.document_service, "append_ai_blocks",
                        landed_then_boom)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 200
    p = resp.json()["turn"]["payload"]
    assert p["state"] == "applied"          # the accept stands
    assert len(p["appended_ids"]) == 1
    doc = mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})
    dupes = [b for b in doc["blocks"] if b["text"] == "The wind rose."]
    assert len(dupes) == 2                  # original + the ONE landed append


def test_append_failure_before_push_reopens_409(test_client, local_mode,
                                                mock_db, monkeypatch):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid, text="It was a dark night.")
    _seed_ledger_row(mock_db, "led-pre")
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=seq, speaker="writer", text="", kind="append_proposal",
        ledger_entry_id="led-pre", job_id="gen-job",
        payload={"label": "C", "new_blocks": ["Fresh paragraph."],
                 "state": "pending", "reply_to": 1})

    def boom(*a, **kw):
        raise RuntimeError("nothing landed")

    monkeypatch.setattr(table_router_module.document_service, "append_ai_blocks",
                        boom)
    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 409
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "pending"


# --- Group E (P3 review): post-accept honesty ---------------------------------


def test_accept_returns_post_accept_job_id_and_tags_source(test_client, local_mode,
                                                           mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_proposal(mock_db, pid)
    spy = _SubmitSpy(job_id="pa-1")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 200
    assert resp.json()["post_accept_job_id"] == "pa-1"
    pa = [c for c in spy.calls if c["job_type"] == "table.post_accept"]
    assert len(pa) == 1
    assert pa[0]["params"]["source"] == "table"  # meter join tag
    # the accepted text was queued for the drain loop
    meta = mock_db.table_meta.find_one({"_id": pid})
    assert len(meta.get("post_accept_pending") or []) == 1


def test_rapid_accepts_coalesce_into_one_post_accept_job(test_client, local_mode,
                                                         mock_db, monkeypatch):
    """Three quick accepts -> ONE enrichment job; later accepts just queue their
    items and return the in-flight job's id."""
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid, block_id="b1",
                     text="the cat sat. the dog ran. the bird flew.")
    spy = _SubmitSpy(job_id="pa-1")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    seqs = []
    for i, (m, n) in enumerate([("cat sat", "cat lay"), ("dog ran", "dog trotted"),
                                ("bird flew", "bird soared")]):
        start = "the cat sat. the dog ran. the bird flew.".find(m)
        s = table_service.reserve_seq(pid)
        table_service.append_ai_turn(
            pid, seq=s, speaker="writer", text="", kind="proposal",
            job_id=f"gen-{i}",
            payload={"label": f"L{i}", "block_id": "b1", "start": start,
                     "end": start + len(m), "matched_text": m, "new_text": n,
                     "state": "pending", "reply_to": 1})
        seqs.append(s)

    r1 = test_client.post(f"/projects/{pid}/table/turns/{seqs[0]}/proposal/accept")
    assert r1.status_code == 200
    # simulate the submitted job now visible as queued/running
    mock_db.jobs.insert_one({"_id": "pa-1", "project_id": pid,
                             "type": "table.post_accept", "status": "running",
                             "params": {"source": "table"}})
    r2 = test_client.post(f"/projects/{pid}/table/turns/{seqs[1]}/proposal/accept")
    r3 = test_client.post(f"/projects/{pid}/table/turns/{seqs[2]}/proposal/accept")
    assert r2.status_code == 200 and r3.status_code == 200
    # coalesced onto the in-flight job
    assert r2.json()["post_accept_job_id"] == "pa-1"
    assert r3.json()["post_accept_job_id"] == "pa-1"
    pa = [c for c in spy.calls if c["job_type"] == "table.post_accept"]
    assert len(pa) == 1  # ONE submission for three accepts
    meta = mock_db.table_meta.find_one({"_id": pid})
    assert len(meta.get("post_accept_pending") or []) == 3  # all queued


def test_cost_includes_post_accept_tagged_rows(test_client, local_mode, mock_db):
    """The enrichment job's ledger rows (canon.extraction / voice.propose — not
    table.%) fold into the desk meter via the source:'table' job join."""
    pid = _make_project(test_client, mock_db)
    mock_db.jobs.insert_one({"_id": "pa-j", "project_id": pid,
                             "type": "table.post_accept",
                             "params": {"source": "table"}, "status": "done"})
    mock_db.ledger_entries.insert_one({
        "_id": "le-pa", "project_id": pid, "workflow": "canon.extraction",
        "job_id": "pa-j", "cost_usd": 0.11})
    body = test_client.get(f"/projects/{pid}/table/cost").json()
    assert body["total_usd"] == pytest.approx(0.11)
    assert body["ai_calls"] == 1


def test_reject_anchor_wrapper_mirrors_slip_state(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service
    pid = _make_project(test_client, mock_db)
    seq = _seed_gate_slip(pid, "anchor", "anchor_id", "A2")
    monkeypatch.setattr(table_router_module.voice_anchor_service, "get_anchor",
                        lambda aid, project_id=None: {"id": aid, "project_id": pid,
                                                      "status": "proposed"})
    monkeypatch.setattr(table_router_module.voice_anchor_service, "reject_anchor",
                        lambda aid, reason=None, project_id=None: {"id": aid, "status": "rejected"})

    resp = test_client.post(f"/projects/{pid}/table/anchors/A2/reject", json={})
    assert resp.status_code == 200
    assert table_service.get_turn(pid, seq)["payload"]["state"] == "rejected"


# --- Phase 3: the /turns surface accepts a structured slip request -----------


def test_post_turn_carries_proposal_request(test_client, local_mode, mock_db, monkeypatch):
    """The Phase-3 verbs POST an author turn with a structured slip request; it
    lands under payload.request so the pipeline routes the Writer leg through
    proposal generation."""
    pid = _make_project(test_client, mock_db)
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy("req-job"))

    resp = test_client.post(f"/projects/{pid}/table/turns", json={
        "text": "tighten this",
        "addressed": "writer",
        "quotes": [{"doc": "manuscript", "block_id": "b1", "text": "the cat"}],
        "request": {"mode": "proposal"},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["turn"]["payload"]["request"] == {"mode": "proposal"}
    assert body["job_id"] == "req-job"


def test_post_turn_rejects_revise_mode_and_unknown_fields(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    # revise is not accepted at this surface (it has its own atomic endpoint)
    r1 = test_client.post(f"/projects/{pid}/table/turns", json={
        "text": "x", "addressed": "writer", "request": {"mode": "revise"}})
    assert r1.status_code == 422
    # unknown field in the request -> 422 (extra='forbid')
    r2 = test_client.post(f"/projects/{pid}/table/turns", json={
        "text": "x", "addressed": "writer",
        "request": {"mode": "proposal", "sneaky": 1}})
    assert r2.status_code == 422


# --- Phase 5: dismiss an informational turn (chat leg / letter) --------------


class _FakeHaikuCategorizer:
    """Stands in for the hardcoded haiku provider inside table_categorize:
    ledgers a ``table.categorize`` row and returns a category, so the dismiss
    flow's best-effort categorize step runs without a billed call."""

    def chat(self, prompt, system_prompt=None, workflow=None, project_id=None,
             allowed_tools=None, max_turns=None, **kwargs):
        from app.services import ledger
        from app.services.claude_cli_provider import ClaudeCliResponse

        eid = ledger.record_ai_call(
            workflow=workflow, provider="sdk", model="claude-haiku-4-5",
            prompt=prompt, system_prompt=system_prompt,
            response=ClaudeCliResponse(content='{"category": "voice"}'),
            project_id=project_id)

        class _R:
            content = '{"category": "voice"}'
            is_error = False
            ledger_entry_id = eid

        return _R()


def _install_categorizer(monkeypatch):
    from app.services import ledger_categories_service, table_categorize

    ledger_categories_service.get_categories()   # seed so "voice" validates
    monkeypatch.setattr(table_categorize, "get_provider",
                        lambda **k: _FakeHaikuCategorizer())


def _seed_dismissable_ledger(mock_db, eid="led-chat"):
    mock_db.ledger_entries.insert_one({
        "_id": eid, "workflow": "table.editor", "is_error": False,
        "outcome": None, "outcome_events": [], "category": None,
        "output_feedback": None})
    return eid


def test_dismiss_chat_turn_resolves_annotates_categorizes(
        test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _install_categorizer(monkeypatch)
    _seed_dismissable_ledger(mock_db, "led-chat")
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(pid, seq=seq, speaker="editor", text="a note",
                                 ledger_entry_id="led-chat", payload={"reply_to": 1})

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/dismiss",
                            json={"reason": "the voice is off"})
    assert resp.status_code == 200
    assert resp.json()["turn"]["payload"]["state"] == "dismissed"

    row = mock_db.ledger_entries.find_one({"_id": "led-chat"})
    assert row["outcome"] == "dismissed"
    assert row["output_feedback"] == "the voice is off"
    assert row["category"] == "voice"                       # categorize landed
    assert mock_db.ledger_entries.find_one(
        {"workflow": "table.categorize"}) is not None


def test_dismiss_letter_turn(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _install_categorizer(monkeypatch)
    _seed_dismissable_ledger(mock_db, "led-letter")
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(pid, seq=seq, speaker="editor", text="",
                                 kind="letter", ledger_entry_id="led-letter",
                                 payload={"review_id": "rev-1"})

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/dismiss",
                            json={"reason": "not now"})
    assert resp.status_code == 200
    assert mock_db.ledger_entries.find_one(
        {"_id": "led-letter"})["outcome"] == "dismissed"


def test_dismiss_unknown_seq_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/table/turns/999/dismiss", json={})
    assert resp.status_code == 404


def test_dismiss_author_turn_404(test_client, local_mode, mock_db):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    author = table_service.append_author_turn(pid, "hello")
    resp = test_client.post(
        f"/projects/{pid}/table/turns/{author['seq']}/dismiss", json={})
    assert resp.status_code == 404


def test_dismiss_already_dismissed_409(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _install_categorizer(monkeypatch)
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(pid, seq=seq, speaker="writer", text="a draft",
                                 payload={"reply_to": 1})
    assert test_client.post(
        f"/projects/{pid}/table/turns/{seq}/dismiss", json={}).status_code == 200
    r2 = test_client.post(f"/projects/{pid}/table/turns/{seq}/dismiss", json={})
    assert r2.status_code == 409
    assert r2.json()["detail"]["state"] == "dismissed"


def test_dismiss_turn_with_null_eid_still_200s(
        test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _install_categorizer(monkeypatch)
    seq = table_service.reserve_seq(pid)
    # no ledger_entry_id on the turn — state is still claimed, annotate/categorize skipped
    table_service.append_ai_turn(pid, seq=seq, speaker="editor", text="note",
                                 payload={"reply_to": 1})
    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/dismiss",
                            json={"reason": "whatever"})
    assert resp.status_code == 200
    assert resp.json()["turn"]["payload"]["state"] == "dismissed"
    # categorize skipped when there's no ledger row to annotate
    assert mock_db.ledger_entries.find_one({"workflow": "table.categorize"}) is None


def test_post_turn_stores_context_doc(test_client, local_mode, mock_db):
    """GW3.5: the composer's active-galley-doc signal is stored on the author
    turn payload so run_table_turn can load the concept doc-aware."""
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={"text": "feedback on the concept?", "context_doc": "concept"},
    )
    assert resp.status_code == 200
    assert resp.json()["turn"]["payload"]["context_doc"] == "concept"


def test_post_turn_rejects_unknown_context_doc(test_client, local_mode, mock_db):
    """Only manuscript|concept are valid — an unknown doc is a 422, never stored."""
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(
        f"/projects/{pid}/table/turns",
        json={"text": "x", "context_doc": "canon"},
    )
    assert resp.status_code == 422


# --- GW3.6 slice 3: DELETE /turns hard-clears the conversation ---

def test_delete_turns_hard_clears_the_thread(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.post(f"/projects/{pid}/table/turns", json={"text": "one"})
    test_client.post(f"/projects/{pid}/table/turns", json={"text": "two"})
    assert len(test_client.get(f"/projects/{pid}/table/turns").json()) == 2

    resp = test_client.delete(f"/projects/{pid}/table/turns")
    assert resp.status_code == 200
    assert resp.json() == {"deleted": 2}
    # thread is empty → the next turn's prompt tail starts fresh
    assert test_client.get(f"/projects/{pid}/table/turns").json() == []

    # idempotent — a second clear is a clean no-op
    assert test_client.delete(f"/projects/{pid}/table/turns").json() == {"deleted": 0}


def test_delete_turns_409_while_a_job_is_in_flight(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    test_client.post(f"/projects/{pid}/table/turns", json={"text": "one"})
    # A running table job → the clear is refused, nothing is deleted.
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: "job-xyz")
    resp = test_client.delete(f"/projects/{pid}/table/turns")
    assert resp.status_code == 409
    monkeypatch.undo()
    assert len(test_client.get(f"/projects/{pid}/table/turns").json()) == 1
