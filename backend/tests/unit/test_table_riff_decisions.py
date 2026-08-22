"""Pitch decisions (take/decline) + riff steer — GW3 Phase 4, Task 8.

Two layers:
- SERVICE tests (``table_db`` + a ledger spy) lock the sticky shared-row outcome
  (Binding 4) and the atomic pitch claim.
- HTTP tests (``test_client`` + ``mock_db``) lock the routes: take → a normal
  proposal request (span if the root brought a manuscript quote, else append),
  take-while-busy rolls the claim back with NOTHING persisted, decline, and steer
  (queued mid-job / idle continuation / 404 on a non-riff).

No billed calls — ``submit_job`` is spied; the provider is never reached.
"""
from __future__ import annotations

import pytest

import app.services.ledger as ledger_mod
from app.core.config import settings
from app.routers import table as table_router_module
from app.services import table_service

from .test_table_router import _SubmitSpy, _make_project

PID = "proj-riff-dec"


@pytest.fixture()
def local_mode():
    """Local-profile mode (Phase 0) so the routes need no auth headers."""
    original_mode, original_username = settings.LOCAL_MODE, settings.LOCAL_USERNAME
    settings.LOCAL_MODE = True
    settings.LOCAL_USERNAME = "local"
    yield
    settings.LOCAL_MODE, settings.LOCAL_USERNAME = original_mode, original_username


# --- service: sticky shared-row outcome (Binding 4) + atomic claim ------------


def _seed_pitches(n=3, *, root_seq=1, segment=1, entry_id="lp"):
    seqs = []
    for i in range(n):
        seq = table_service.reserve_seq(PID)
        table_service.append_ai_turn(
            PID, seq=seq, speaker="editor", text=f"pitch {i}",
            kind="riff_pitch", ledger_entry_id=entry_id,
            payload={"label": f"L{i}", "text": f"t{i}", "reply_to": root_seq,
                     "segment": segment, "state": "pending"})
        seqs.append(seq)
    return seqs


def test_claim_pitch_is_atomic_one_winner(table_db):
    (seq,) = _seed_pitches(1)
    first = table_service.claim_pitch(PID, seq, "taken")
    second = table_service.claim_pitch(PID, seq, "declined")
    assert first is not None and first["payload"]["state"] == "taken"
    assert second is None  # exactly one decision wins the pending claim


def test_sticky_take_then_decline_stays_accepted(table_db, monkeypatch):
    recorded = []
    monkeypatch.setattr(ledger_mod, "replace_outcome",
                        lambda eid, o: recorded.append((eid, o["action"])))
    seqs = _seed_pitches(3)
    table_service.claim_pitch(PID, seqs[0], "taken")
    table_service.settle_pitch_ledger_outcome(PID, 1, 1)
    table_service.claim_pitch(PID, seqs[1], "declined")
    table_service.settle_pitch_ledger_outcome(PID, 1, 1)
    assert [a for _, a in recorded] == ["accepted", "accepted"]  # never downgraded
    assert all(eid == "lp" for eid, _ in recorded)               # shared row


def test_sticky_take_then_supersede_stays_accepted(table_db, monkeypatch):
    recorded = []
    monkeypatch.setattr(ledger_mod, "replace_outcome",
                        lambda eid, o: recorded.append(o["action"]))
    seqs = _seed_pitches(3)
    table_service.claim_pitch(PID, seqs[0], "taken")
    table_service.settle_pitch_ledger_outcome(PID, 1, 1)
    table_service.supersede_pending_pitches(PID, 1, 1)
    table_service.settle_pitch_ledger_outcome(PID, 1, 1)
    assert recorded == ["accepted", "accepted"]
    # the two untaken pitches were superseded, the taken one untouched
    states = [(t["payload"]["state"]) for t in table_service.find_riff_pitches(PID, 1, 1)]
    assert sorted(states) == ["superseded", "superseded", "taken"]


def test_reopen_pitch_after_steer_supersede_goes_superseded_not_pending(table_db):
    """Group C4: rolling back a taken pitch whose segment was superseded by a
    steer meanwhile must NOT strand it PENDING in a dead segment (settle would
    never resolve) — it rejoins its superseded siblings."""
    import app.services.table_decisions as td

    seqs = _seed_pitches(3, segment=1)
    table_service.claim_pitch(PID, seqs[0], "taken")          # a take claimed it
    table_service.supersede_pending_pitches(PID, 1, 1)        # a steer superseded the rest
    # the take's effect fails -> the scaffolding rolls the claim back
    td._reopen_pitch(PID, seqs[0])
    assert table_service.get_turn(PID, seqs[0])["payload"]["state"] == "superseded"


def test_reopen_pitch_no_steer_goes_pending(table_db):
    """C4 (control): with no steer, a rolled-back take reopens to PENDING as before."""
    import app.services.table_decisions as td

    seqs = _seed_pitches(3, segment=1)
    table_service.claim_pitch(PID, seqs[0], "taken")
    td._reopen_pitch(PID, seqs[0])
    assert table_service.get_turn(PID, seqs[0])["payload"]["state"] == "pending"


def test_sticky_decline_all_dismisses_only_on_last(table_db, monkeypatch):
    recorded = []
    monkeypatch.setattr(ledger_mod, "replace_outcome",
                        lambda eid, o: recorded.append(o["action"]))
    seqs = _seed_pitches(3)
    table_service.claim_pitch(PID, seqs[0], "declined")
    table_service.settle_pitch_ledger_outcome(PID, 1, 1)
    table_service.claim_pitch(PID, seqs[1], "declined")
    table_service.settle_pitch_ledger_outcome(PID, 1, 1)
    assert recorded == []  # still one pending — nothing recorded yet
    table_service.claim_pitch(PID, seqs[2], "declined")
    table_service.settle_pitch_ledger_outcome(PID, 1, 1)
    assert recorded == ["dismissed"]  # only when the LAST undecided resolves


# --- HTTP: the routes --------------------------------------------------------


def _seed_root_and_pitch(mock_db, pid, *, root_quote=True, segment=1, entry_id="lp"):
    quotes = ([{"doc": "manuscript", "block_id": "b1", "text": "The tide went out."}]
              if root_quote else None)
    root = table_service.append_author_turn(pid, "kick this around", quotes=quotes,
                                            request={"mode": "riff"})
    seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=seq, speaker="editor", text="pitch body", kind="riff_pitch",
        ledger_entry_id=entry_id,
        payload={"label": "Cooler open", "text": "start on the tide",
                 "reply_to": root["seq"], "segment": segment, "state": "pending"})
    return root["seq"], seq


def _take_turns(pid):
    return [t for t in table_service.list_turns(pid)
            if t["speaker"] == "author" and t["text"].startswith("Take:")]


def test_take_pitch_span_persists_take_turn_and_submits(
        test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _root, pitch_seq = _seed_root_and_pitch(mock_db, pid, root_quote=True)
    spy = _SubmitSpy(job_id="take-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)

    resp = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/take")
    assert resp.status_code == 200
    assert resp.json()["job_id"] == "take-job"
    assert table_service.get_turn(pid, pitch_seq)["payload"]["state"] == "taken"

    (take,) = _take_turns(pid)
    req = take["payload"]["request"]
    assert req["mode"] == "proposal" and req["pitch_ref"] == pitch_seq
    assert "Cooler open" in req["instruction"]                 # pitch folded in
    assert take["quotes"][0]["block_id"] == "b1"               # root selection carried
    assert take["addressed"] == "writer"
    assert spy.calls[-1]["job_type"] == "table.turn"


def test_take_pitch_without_root_quote_is_append(
        test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _root, pitch_seq = _seed_root_and_pitch(mock_db, pid, root_quote=False)
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)

    resp = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/take")
    assert resp.status_code == 200
    (take,) = _take_turns(pid)
    assert take["payload"]["request"]["mode"] == "append"
    assert not take.get("quotes")


def test_take_pitch_concept_rooted_is_append_not_span(
        test_client, local_mode, mock_db, monkeypatch):
    """Group E: a riff rooted on a CONCEPT quote (not the manuscript) must Take
    as an APPEND request — never mis-route the concept quote into a span proposal
    (which would resolve against the manuscript and falsely 'move')."""
    pid = _make_project(test_client, mock_db)
    root = table_service.append_author_turn(
        pid, "riff on the theme",
        quotes=[{"doc": "concept", "block_id": "c1", "text": "the theme of tides"}],
        request={"mode": "riff"})
    pitch_seq = table_service.reserve_seq(pid)
    table_service.append_ai_turn(
        pid, seq=pitch_seq, speaker="editor", text="pitch body", kind="riff_pitch",
        ledger_entry_id="lp",
        payload={"label": "Cooler open", "text": "start on the tide",
                 "reply_to": root["seq"], "segment": 1, "state": "pending"})
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)

    resp = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/take")
    assert resp.status_code == 200
    (take,) = _take_turns(pid)
    assert take["payload"]["request"]["mode"] == "append"  # NOT proposal
    assert not take.get("quotes")                          # concept quote not carried


def test_take_pitch_returns_turn_seq_for_stalled_retry(
        test_client, local_mode, mock_db, monkeypatch):
    """Group B2: the take response carries the persisted Take turn's seq so the
    slip can arm the stalled-retry banner (via /reply on that turn) when the job
    couldn't start (job_id=None)."""
    pid = _make_project(test_client, mock_db)
    _root, pitch_seq = _seed_root_and_pitch(mock_db, pid, root_quote=True)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)

    # submit fails -> job_id None, but the Take turn is persisted and its seq is
    # returned so the frontend can offer Retry.
    def boom(*a, **k):
        raise RuntimeError("submit down")
    monkeypatch.setattr(table_router_module, "submit_job", boom)

    resp = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/take")
    assert resp.status_code == 200
    body = resp.json()
    assert body["job_id"] is None
    (take,) = _take_turns(pid)
    assert body["turn_seq"] == take["seq"]            # the retry target
    assert table_service.get_turn(pid, pitch_seq)["payload"]["state"] == "taken"


def test_take_pitch_already_decided_409_includes_state(
        test_client, local_mode, mock_db, monkeypatch):
    """Group J3: a lost TOCTOU claim (AlreadyDecided) 409s WITH the authoritative
    state so the UI settles the slip instead of showing a raw error."""
    import app.services.table_decisions as td
    pid = _make_project(test_client, mock_db)
    _root, pitch_seq = _seed_root_and_pitch(mock_db, pid)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())

    def raise_decided(*a, **k):
        raise td.AlreadyDecided("lost the race")
    monkeypatch.setattr(table_router_module.table_decisions, "decide", raise_decided)

    resp = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/take")
    assert resp.status_code == 409
    assert "state" in resp.json()["detail"]           # authoritative state present


def test_take_pitch_while_busy_409_and_rolls_back(
        test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _root, pitch_seq = _seed_root_and_pitch(mock_db, pid)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: "busy")
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/take")
    assert resp.status_code == 409
    # claim rolled back to pending, NOTHING persisted, no job submitted
    assert table_service.get_turn(pid, pitch_seq)["payload"]["state"] == "pending"
    assert _take_turns(pid) == []
    assert spy.calls == []


def test_take_then_second_decision_409(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _root, pitch_seq = _seed_root_and_pitch(mock_db, pid)
    monkeypatch.setattr(table_router_module, "submit_job", _SubmitSpy())
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)
    assert test_client.post(
        f"/projects/{pid}/table/turns/{pitch_seq}/pitch/take").status_code == 200
    r2 = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/decline")
    assert r2.status_code == 409  # already decided — loser 409s


def test_decline_pitch(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _root, pitch_seq = _seed_root_and_pitch(mock_db, pid)
    resp = test_client.post(f"/projects/{pid}/table/turns/{pitch_seq}/pitch/decline")
    assert resp.status_code == 200
    assert resp.json()["turn"]["payload"]["state"] == "declined"


def test_steer_on_non_riff_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    plain = table_service.append_author_turn(pid, "just a note")
    resp = test_client.post(f"/projects/{pid}/table/turns/{plain['seq']}/riff/steer",
                            json={"text": "go darker"})
    assert resp.status_code == 404


def test_steer_mid_job_409_busy_and_persists_nothing(
        test_client, local_mode, mock_db, monkeypatch):
    """Group C1/C3: a steer while a turn is in flight 409s (with the running job
    id) — the old {queued:true} promise was unkeepable and silently lost the
    steer. NOTHING is persisted, so the desk never accrues a stranded steer turn."""
    pid = _make_project(test_client, mock_db)
    root = table_service.append_author_turn(pid, "kick", request={"mode": "riff"})
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: "running")
    spy = _SubmitSpy()
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/turns/{root['seq']}/riff/steer",
                            json={"text": "push it darker"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["job_id"] == "running"
    assert spy.calls == []  # no continuation submitted while a job runs
    steers = [t for t in table_service.list_turns(pid)
              if (t.get("payload") or {}).get("riff_steer")]
    assert steers == []  # nothing persisted on the busy path


def test_steer_idle_supersedes_pendings_and_continues(
        test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    root_seq, pitch_seq = _seed_root_and_pitch(mock_db, pid, segment=1)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)
    spy = _SubmitSpy(job_id="cont-job")
    monkeypatch.setattr(table_router_module, "submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/table/turns/{root_seq}/riff/steer",
                            json={"text": "new angle"})
    assert resp.status_code == 200 and resp.json()["job_id"] == "cont-job"
    # the segment-1 pending pitch was superseded
    assert table_service.get_turn(pid, pitch_seq)["payload"]["state"] == "superseded"
    # the steer turn became the continuation trigger (segment 2, full budget)
    steer = [t for t in table_service.list_turns(pid)
             if (t.get("payload") or {}).get("riff_steer")][0]
    assert steer["payload"]["request"] == {"mode": "riff", "segment": 2,
                                           "reply_to": root_seq}
    assert spy.calls[-1]["params"]["author_seq"] == steer["seq"]
    # B1: the steer turn is addressed to the writer, so a failed continuation's
    # Retry (a /reply on it) has an addressee and doesn't 422.
    assert steer["addressed"] == "writer"
    # C5: the continuation is submitted EXCLUSIVELY (the atomic one-active backstop)
    assert spy.calls[-1]["exclusive"] is True


def test_steer_submit_failure_503_leaves_pitches_decidable(
        test_client, local_mode, mock_db, monkeypatch):
    """Group C2: supersede+settle run only AFTER a successful submit, so a submit
    503 leaves the segment's pitches PENDING (decidable) and the steer inert —
    never a half-torn-down segment with orphaned pitches."""
    pid = _make_project(test_client, mock_db)
    root_seq, pitch_seq = _seed_root_and_pitch(mock_db, pid, segment=1)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)

    def boom(*a, **k):
        raise RuntimeError("submit down")
    monkeypatch.setattr(table_router_module, "submit_job", boom)

    resp = test_client.post(f"/projects/{pid}/table/turns/{root_seq}/riff/steer",
                            json={"text": "new angle"})
    assert resp.status_code == 503
    # the pitch was NOT superseded — it is still decidable
    assert table_service.get_turn(pid, pitch_seq)["payload"]["state"] == "pending"


def test_steer_lost_one_active_race_409(
        test_client, local_mode, mock_db, monkeypatch):
    """Group C5: if the atomic one-active backstop loses a TOCTOU race after the
    guard passed, the steer 409s with the winner's id and does NOT tear down the
    segment (pitches stay pending)."""
    from app.services.job_service import JobInFlightError
    pid = _make_project(test_client, mock_db)
    root_seq, pitch_seq = _seed_root_and_pitch(mock_db, pid, segment=1)
    monkeypatch.setattr(table_router_module, "has_running_table_job", lambda p: None)

    def race(*a, **k):
        raise JobInFlightError("winner-job")
    monkeypatch.setattr(table_router_module, "submit_job", race)

    resp = test_client.post(f"/projects/{pid}/table/turns/{root_seq}/riff/steer",
                            json={"text": "new angle"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["job_id"] == "winner-job"
    assert table_service.get_turn(pid, pitch_seq)["payload"]["state"] == "pending"
