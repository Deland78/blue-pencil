"""Claiming + decision-race end-to-end (GW3 Phase 3 "The Slips", Task 8).

Full-stack over mongomock (router -> table_service -> document_service): the
proposal decision endpoints applying through the REAL attribution machinery
(``apply_span`` / ``append_ai_blocks`` / ``save_blocks``), the CAS race between
an accept and a concurrent autosave, and server-authoritative claiming (a writer
edit of an accepted blue-pencil paragraph flips it back to black).

These use the app ``test_client`` + ``mock_db`` fixtures (mongomock, LOCAL_MODE),
so they run in the CI gate and make ZERO billed calls (submit_job — which would
otherwise spawn the best-effort post_accept enrichment — is spied out).
"""
import hashlib

import pytest
from bson import ObjectId

from app.core.config import settings
from app.routers import table as table_router_module


class _SubmitSpy:
    def __init__(self, job_id="job-x"):
        self.job_id = job_id
        self.calls = []

    def __call__(self, job_type, target, project_id=None, params=None):
        self.calls.append({"job_type": job_type, "params": params})
        return self.job_id


@pytest.fixture()
def local_mode():
    orig_mode, orig_user = settings.LOCAL_MODE, settings.LOCAL_USERNAME
    settings.LOCAL_MODE, settings.LOCAL_USERNAME = True, "local"
    yield
    settings.LOCAL_MODE, settings.LOCAL_USERNAME = orig_mode, orig_user


def _make_project(test_client, mock_db) -> str:
    test_client.get("/projects/")
    user = mock_db.users.find_one({"username": "local"})
    r = mock_db.projects.insert_one({
        "title": "T", "owner_id": str(user["_id"]), "genre": ["Science Fiction"],
        "target_audience": "General Audience", "description": "d", "deleted_at": None})
    return str(r.inserted_id)


def _seed_manuscript(mock_db, pid, block_id="b1", text="the cat sat on the mat",
                     origin="writer"):
    from app.services import document_service
    document_service.get_or_create_manuscript(pid)
    mock_db.documents.update_one(
        {"project_id": pid, "kind": "manuscript"},
        {"$set": {"blocks": [{"id": block_id, "type": "paragraph",
                              "origin": origin, "text": text}],
                  "word_count": len(text.split())}})


def _seed_span_proposal(mock_db, pid, matched="cat", new="tabby", start=4, end=7):
    from app.services import table_service
    mock_db.ledger_entries.insert_one({"_id": "led-1", "project_id": pid,
                                       "workflow": "table.proposal",
                                       "outcome_events": [], "cost_usd": 0.01})
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=seq, speaker="writer", text="", kind="proposal",
        ledger_entry_id="led-1", job_id="gen-job",
        payload={"label": "L", "block_id": "b1", "start": start, "end": end,
                 "matched_text": matched, "new_text": new, "state": "pending",
                 "reply_to": 1})
    return seq


def _blocks(mock_db, pid):
    return mock_db.documents.find_one({"project_id": pid, "kind": "manuscript"})["blocks"]


def _full_text(mock_db, pid):
    return "".join(b["text"] for b in _blocks(mock_db, pid))


# --- DM3: accept vs concurrent autosave — exactly one wins, loser 409, no loss


def test_accept_loses_cas_race_to_autosave_409_no_text_lost(
        test_client, local_mode, mock_db, monkeypatch):
    """A writer autosave lands in apply_span's CAS window (injected via the
    pre-apply snapshot hook): the accept's guarded write refuses (409 stale), the
    proposal rolls back to pending, and the writer's text survives intact."""
    import app.services.document_service as ds

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid, text="the cat sat on the mat")
    seq = _seed_span_proposal(mock_db, pid)
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())

    orig_snap = ds._snapshot_if_differs
    fired = {"n": 0}

    def racing_snap(project_id, name, *a, **kw):
        # Fire the competing autosave EXACTLY once, during the accept's apply_span
        # (between its updated_at read and its CAS write) — moving updated_at so the
        # guarded write misses.
        if fired["n"] == 0 and name == "autosaved before fix":
            fired["n"] += 1
            ds.save_blocks(project_id, [{"id": "b1", "type": "paragraph",
                                         "text": "the cat purred loudly"}])
        return orig_snap(project_id, name, *a, **kw)

    monkeypatch.setattr(ds, "_snapshot_if_differs", racing_snap)

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 409
    assert resp.json()["detail"]["stale"] is True

    # the writer's autosave survived; the accept's replacement never landed
    full = _full_text(mock_db, pid)
    assert "purred loudly" in full
    assert "tabby" not in full
    # the proposal rolled back to pending (re-draftable), flagged stale
    from app.services import table_service
    p = table_service.get_turn(pid, seq)["payload"]
    assert p["state"] == "pending"
    assert p["stale"] is True


def test_accept_then_uninterrupted_applies_ai_edit(test_client, local_mode, mock_db, monkeypatch):
    """The happy path (no race): accept applies, the edited span carries ai_edit
    provenance."""
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_span_proposal(mock_db, pid)
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())

    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept")
    assert resp.status_code == 200
    blocks = _blocks(mock_db, pid)
    assert "tabby" in "".join(b["text"] for b in blocks)
    assert any(b["origin"] == "ai_edit" for b in blocks)


# --- DM1 claiming: writer edits the accepted blue-pencil span -> flips to black


def test_accepted_edit_is_claimed_by_a_writer_edit(test_client, local_mode, mock_db, monkeypatch):
    from app.services import document_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_span_proposal(mock_db, pid)
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())

    assert test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept").status_code == 200
    blocks = _blocks(mock_db, pid)
    ai_edit = next(b for b in blocks if b["origin"] == "ai_edit")

    # the writer edits that blue-pencil block (full-PUT autosave): server-authoritative
    # claiming flips the block wholly to writer/black.
    new_blocks = [dict(b) for b in blocks]
    for b in new_blocks:
        if b["id"] == ai_edit["id"]:
            b["text"] = b["text"] + " indeed"
    document_service.save_blocks(pid, new_blocks)

    after = _blocks(mock_db, pid)
    claimed = next(b for b in after if b["id"] == ai_edit["id"])
    assert claimed["origin"] == "writer"
    assert claimed.get("job_id") is None


# --- accepted append: new blocks are ai_draft --------------------------------


def test_accepted_append_blocks_are_ai_draft(test_client, local_mode, mock_db, monkeypatch):
    from app.services import table_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid, text="It was a dark night.")
    mock_db.ledger_entries.insert_one({"_id": "led-a", "project_id": pid,
                                       "workflow": "table.proposal",
                                       "outcome_events": [], "cost_usd": 0.01})
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=seq, speaker="writer", text="", kind="append_proposal",
        ledger_entry_id="led-a", job_id="gen-job",
        payload={"label": "C", "new_blocks": ["The wind rose."],
                 "state": "pending", "reply_to": 1})

    assert test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/accept").status_code == 200
    appended = [b for b in _blocks(mock_db, pid) if b["text"] == "The wind rose."]
    assert len(appended) == 1
    assert appended[0]["origin"] == "ai_draft"


# --- DM2: decline leaves the manuscript checksum-identical -------------------


def test_decline_manuscript_checksum_identical(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(mock_db, pid)
    seq = _seed_span_proposal(mock_db, pid)

    def _checksum():
        return hashlib.sha256(
            repr(_blocks(mock_db, pid)).encode("utf-8")).hexdigest()

    before = _checksum()
    resp = test_client.post(f"/projects/{pid}/table/turns/{seq}/proposal/decline")
    assert resp.status_code == 200
    assert _checksum() == before  # byte-for-byte identical


def test_unknown_project_decision_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())
    assert test_client.post(
        f"/projects/{missing}/table/turns/1/proposal/accept").status_code == 404
