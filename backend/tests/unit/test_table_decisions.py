"""Shared decision scaffolding (R3, P3 deferral).

``table_decisions.decide`` is the atomic claim -> effect -> outcome spine shared
by every decideable slip (proposal / append_proposal now; riff_pitch in Phase 4
Task 8). Uses the shared ``table_db`` fixture (mongomock swap) from conftest.
No billed calls — ledger.set_outcome is spied.
"""
from __future__ import annotations

import pytest

from app.services import table_decisions, table_service

PID = "proj-dec"


def _seed_proposal(seq, state="pending"):
    return table_service.append_ai_turn(
        PID, seq=seq, speaker="writer", text="", kind="proposal",
        payload={"label": "L", "block_id": "b1", "start": 0, "end": 3,
                 "matched_text": "abc", "new_text": "xyz", "state": state,
                 "reply_to": 1},
        ledger_entry_id="led-1")


def test_decide_claims_and_records_outcome(table_db, monkeypatch):
    """(a)+(c): the claim moves pending->final atomically, the effect runs against
    the claimed (after-image) turn, and success records the action's ledger
    outcome exactly once."""
    outcomes = []
    monkeypatch.setattr(table_decisions.ledger, "set_outcome",
                        lambda lid, o: outcomes.append((lid, o)))
    seq = table_service.reserve_seq(PID)
    _seed_proposal(seq)

    ran = []
    result = table_decisions.decide(
        PID, seq, "proposal", "accept",
        effect_fn=lambda claimed: ran.append(claimed["payload"]["state"]),
        ledger_entry_id="led-1")

    assert ran == ["applied"]  # effect sees the AFTER-image
    assert result["payload"]["state"] == "applied"
    assert outcomes == [("led-1", {"action": "accepted", "proposal_seq": seq})]


def test_decide_second_call_raises_already_decided(table_db, monkeypatch):
    """(a): exactly one concurrent decision wins; the loser gets AlreadyDecided
    (the router turns that into a 409)."""
    monkeypatch.setattr(table_decisions.ledger, "set_outcome", lambda lid, o: None)
    seq = table_service.reserve_seq(PID)
    _seed_proposal(seq)

    table_decisions.decide(PID, seq, "proposal", "decline",
                           effect_fn=lambda c: None, ledger_entry_id="led-1")
    with pytest.raises(table_decisions.AlreadyDecided):
        table_decisions.decide(PID, seq, "proposal", "decline",
                               effect_fn=lambda c: None, ledger_entry_id="led-1")


def test_decide_effect_failure_rolls_back_and_reraises(table_db, monkeypatch):
    """(b): an effect exception rolls the claim back to pending and re-raises; no
    ledger outcome is recorded on the failed path."""
    recorded = []
    monkeypatch.setattr(table_decisions.ledger, "set_outcome",
                        lambda lid, o: recorded.append(o))
    seq = table_service.reserve_seq(PID)
    _seed_proposal(seq)

    def boom(claimed):
        raise RuntimeError("apply failed")

    with pytest.raises(RuntimeError):
        table_decisions.decide(PID, seq, "proposal", "accept",
                               effect_fn=boom, ledger_entry_id="led-1")

    assert table_service.get_turn(PID, seq)["payload"]["state"] == "pending"
    assert recorded == []


def test_decide_on_error_hook_overrides_rollback(table_db, monkeypatch):
    """The optional on_error hook receives (project_id, seq, exc) and owns the
    rollback (span-accept uses it for stale-aware reopen; Task 8's pitch take
    reuses it). The original exception still propagates."""
    monkeypatch.setattr(table_decisions.ledger, "set_outcome", lambda lid, o: None)
    seq = table_service.reserve_seq(PID)
    _seed_proposal(seq)
    seen = {}

    def on_error(pid, s, exc):
        seen["exc"] = exc
        table_service.reopen_proposal(pid, s, stale=True)

    with pytest.raises(KeyError):
        table_decisions.decide(
            PID, seq, "proposal", "accept",
            effect_fn=lambda c: (_ for _ in ()).throw(KeyError("gone")),
            on_error=on_error)

    assert isinstance(seen["exc"], KeyError)
    turn = table_service.get_turn(PID, seq)
    assert turn["payload"]["state"] == "pending"
    assert turn["payload"]["stale"] is True


def test_decide_unknown_kind_or_action_raises_value_error(table_db):
    """(d): an unregistered (kind, action) is a programming error -> ValueError."""
    seq = table_service.reserve_seq(PID)
    _seed_proposal(seq)
    with pytest.raises(ValueError):
        table_decisions.decide(PID, seq, "bogus_kind", "accept",
                               effect_fn=lambda c: None)
    with pytest.raises(ValueError):
        table_decisions.decide(PID, seq, "proposal", "bogus_action",
                               effect_fn=lambda c: None)
