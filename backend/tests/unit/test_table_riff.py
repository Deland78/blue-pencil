"""The riff leg engine (GW3 Phase 4, Task 7).

``table_riff.run_riff`` runs one riff SEGMENT: RIFF_ROUNDS rounds of (editor,
writer) prose legs + one pitches leg = 3 provider calls max (RIFF_ROUNDS=1 since
GW3.1 #3 — one editor→writer round, then yield to the user). Per-segment budgets
(the develop-starvation lesson designed in structurally), leg-indexed retry
checkpoints (the double-bill guard), and durable errors are locked here.

The provider factory is monkeypatched everywhere (``table_riff.get_provider``) —
NO billed calls. Uses the shared ``table_db`` + FakeProvider/FakeResp/FakeCtx
fixtures from conftest.
"""
from __future__ import annotations

import json

import pytest

from app.prompts.table_prompts import concept_mode_preamble
from app.services import table_riff, table_service

from .conftest import FakeCtx, FakeProvider, FakeResp

PID = "proj-riff"
PCTX = {"rules": [], "examples": [], "anchors": [], "canon": ""}


def _install(monkeypatch, provider):
    monkeypatch.setattr(table_riff, "get_provider",
                        lambda model="opus", effort="high", timeout=600: provider)


def _seed_root(quotes=None):
    """Persist the author turn that starts the riff (the root), carrying the
    kicked-around selection as quote chips."""
    return table_service.append_author_turn(
        PID, "Kick this around.",
        quotes=quotes or [{"doc": "manuscript", "block_id": "b1",
                           "text": "The tide went out."}],
        request={"mode": "riff"})


def _pitches(*pairs):
    return FakeResp(json.dumps({"pitches": [{"label": lb, "text": tx}
                                            for lb, tx in pairs]}),
                    ledger_entry_id="lp")


def _riffs():
    return [t for t in table_service.list_turns(PID) if t["kind"] == "riff"]


def _pitch_turns():
    return [t for t in table_service.list_turns(PID) if t["kind"] == "riff_pitch"]


def test_happy_path_one_round_then_pitches(table_db, monkeypatch):
    _install(monkeypatch, FakeProvider([
        FakeResp("editor r1", ledger_entry_id="l1", deltas=["ed", "1"]),
        FakeResp("writer r1", ledger_entry_id="l2"),
        _pitches(("Cooler open", "Start on the tide."),
                 ("Villain first", "Lead with the antagonist.")),
    ]))
    author = _seed_root()
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    riffs = _riffs()
    assert [r["payload"]["leg"] for r in riffs] == [1, 2]  # one editor→writer round
    assert [r["speaker"] for r in riffs] == ["editor", "writer"]
    assert all(r["payload"]["segment"] == 1 for r in riffs)
    assert all(r["payload"]["reply_to"] == author["seq"] for r in riffs)
    assert riffs[0]["text"] == "editor r1"

    pitches = _pitch_turns()
    assert [p["payload"]["label"] for p in pitches] == ["Cooler open", "Villain first"]
    assert all(p["payload"]["state"] == "pending" for p in pitches)
    assert all(p["payload"]["reply_to"] == author["seq"] for p in pitches)
    # one provider call → one ledger row: every pitch shares it (Binding 4).
    assert {p["ledger_entry_id"] for p in pitches} == {"lp"}
    assert pitches[0]["text"] == "Start on the tide."


def test_riff_legs_and_pitches_pass_a_cache_prefix(table_db, monkeypatch):
    """GW3.2 Component 1b: every riff leg (editor, writer) and the pitches leg
    threads its per-project substrate as ``cache_prefix``. Even an empty PCTX
    renders non-empty substrate sections (canon/hard-constraint defaults), so the
    prefix is a real string on all three calls."""
    prov = FakeProvider([
        FakeResp("e1"), FakeResp("w1"),
        _pitches(("A", "a")),
    ])
    _install(monkeypatch, prov)
    author = _seed_root()
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    assert len(prov.calls) == 3  # 2 prose legs + 1 pitches
    for call in prov.calls:
        assert call["cache_prefix"], call


def test_riff_over_concept_quotes_gets_concept_framing(table_db, monkeypatch):
    """A3 DM: a riff whose ROOT selection is all-concept quotes runs in concept
    mode — the concept preamble is prepended to EVERY leg's system prompt (editor,
    writer, and pitches), not just the chat legs. Otherwise the personas improvise
    at manuscript altitude over premise/sketch material."""
    prov = FakeProvider([
        FakeResp("e1"), FakeResp("w1"),
        _pitches(("A", "a")),
    ])
    _install(monkeypatch, prov)
    author = _seed_root(quotes=[{"doc": "concept", "block_id": "c1",
                                 "text": "A city that forgets its dead."}])
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    preamble = concept_mode_preamble()
    assert preamble  # a real, non-empty framing (guards a vacuous startswith)
    assert len(prov.calls) == 3  # 2 prose legs + 1 pitches
    for call in prov.calls:
        assert call["system_prompt"].startswith(preamble)


def test_riff_over_manuscript_quotes_no_concept_framing(table_db, monkeypatch):
    """Regression guard: a manuscript-quote riff must NOT get concept framing —
    concept mode fires ONLY when every root quote is from the concept doc."""
    prov = FakeProvider([
        FakeResp("e1"), FakeResp("w1"),
        _pitches(("A", "a")),
    ])
    _install(monkeypatch, prov)
    author = _seed_root()  # default: a manuscript quote
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    preamble = concept_mode_preamble()
    for call in prov.calls:
        assert not call["system_prompt"].startswith(preamble)


def test_steer_segment_gets_full_budget_never_starved(table_db, monkeypatch):
    """DM2 (starvation regression): a segment-2 steer continuation runs its FULL
    2-leg budget even though segment 1 already consumed 2 legs — budgets are
    per-segment by construction (GW3.1 #3: RIFF_ROUNDS=1)."""
    author = _seed_root()
    _install(monkeypatch, FakeProvider([
        FakeResp("e1"), FakeResp("w1"),
        _pitches(("A", "a")),
    ]))
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    _install(monkeypatch, FakeProvider([
        FakeResp("e1b"), FakeResp("w1b"),
        _pitches(("B", "b")),
    ]))
    table_riff.run_riff(FakeCtx(), PID, author,
                        {"mode": "riff", "segment": 2, "reply_to": author["seq"]},
                        project={}, persona_ctx=PCTX)

    seg2 = [r for r in _riffs() if r["payload"]["segment"] == 2]
    assert [r["payload"]["leg"] for r in seg2] == [1, 2]  # full budget, unstarved
    seg2_pitches = [p for p in _pitch_turns() if p["payload"]["segment"] == 2]
    assert [p["payload"]["label"] for p in seg2_pitches] == ["B"]


def test_retry_resumes_at_failed_leg_no_rebill(table_db, monkeypatch):
    """DM2 (double-bill regression): kill the provider at leg 2, re-run — leg 1 is
    NOT re-run. Provider calls: run1 = leg 1 + the FAILED leg-2 attempt (2);
    run2 = leg 2 retry + pitches (2) = 4 total. Exactly one persisted riff turn per
    leg, no duplicates; ledger rows == distinct ids across the riff's AI turns.
    (GW3.1 #3: RIFF_ROUNDS=1 → one editor→writer round + pitches = 3 calls/segment.)"""
    author = _seed_root()
    prov1 = FakeProvider([
        FakeResp("e1", ledger_entry_id="l1"),
        FakeResp("boom", is_error=True),          # leg 2 fails
    ])
    _install(monkeypatch, prov1)
    with pytest.raises(RuntimeError):
        table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                            project={}, persona_ctx=PCTX)
    assert len(prov1.calls) == 2

    prov2 = FakeProvider([
        FakeResp("w1", ledger_entry_id="l2"),     # leg 2 retry
        _pitches(("A", "a")),                      # pitches (ledger_entry_id="lp")
    ])
    _install(monkeypatch, prov2)
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)
    assert len(prov2.calls) == 2

    riffs = _riffs()
    assert [r["payload"]["leg"] for r in riffs] == [1, 2]  # one per leg, no dup
    assert len(_pitch_turns()) == 1
    # DM2: distinct ledger ids over the riff's AI turns == provider calls that
    # produced a persisted turn (2 legs + 1 shared pitches row = 3 ids).
    ids = ({r["ledger_entry_id"] for r in riffs}
           | {p["ledger_entry_id"] for p in _pitch_turns()})
    assert ids == {"l1", "l2", "lp"}


def test_provider_error_persists_durable_system_turn_and_raises(table_db, monkeypatch):
    author = _seed_root()
    _install(monkeypatch, FakeProvider([FakeResp("kaboom", is_error=True)]))
    with pytest.raises(RuntimeError):
        table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                            project={}, persona_ctx=PCTX)

    sys_turns = [t for t in table_service.list_turns(PID)
                 if t["speaker"] == "system" and t["payload"].get("error")]
    assert len(sys_turns) == 1
    assert sys_turns[0]["payload"]["reply_to"] == author["seq"]
    assert "kaboom" not in sys_turns[0]["text"]      # sanitized, never raw
    assert _riffs() == []                             # failed leg persists no riff turn


def test_interjection_between_legs_lands_in_next_prompt(table_db, monkeypatch):
    author = _seed_root()

    def interject(idx):
        if idx == 0:  # right after the first (editor) leg's provider call
            table_service.append_author_turn(PID, "INTERJECTION_MARKER")

    prov = FakeProvider([
        FakeResp("e1"), FakeResp("w1"),
        _pitches(("A", "a")),
    ], on_call=interject)
    _install(monkeypatch, prov)
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    # leg 2 (writer, call index 1) rebuilt history fresh → sees the interjection.
    assert "INTERJECTION_MARKER" in prov.calls[1]["prompt"]
    # allowed_tools=[] and max_turns=1 on every leg (the no-tools contract).
    assert all(c["allowed_tools"] == [] and c["max_turns"] == 1 for c in prov.calls)


# --- Group A: pitches-leg atomicity + idempotent fan-out ----------------------


def _two_legs():
    # One editor→writer round (RIFF_ROUNDS=1, GW3.1 #3).
    return [FakeResp("editor r1", ledger_entry_id="l1"),
            FakeResp("writer r1", ledger_entry_id="l2")]


def test_pitches_envelope_persisted_then_fanout_heals_without_rebill(table_db, monkeypatch):
    from app.core.database import db as dbmod

    _install(monkeypatch, FakeProvider(_two_legs() + [
        _pitches(("A", "alpha"), ("B", "beta"), ("C", "gamma"))]))
    author = _seed_root()
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    # the whole validated set was persisted as ONE envelope, indexed per pitch.
    env = table_service.get_riff_pitches_envelope(PID, author["seq"], 1)
    assert env is not None and len(env["pitches"]) == 3
    assert [p["payload"]["pitch_index"] for p in _pitch_turns()] == [0, 1, 2]
    assert all(p["payload"]["count"] == 3 for p in _pitch_turns())

    # a row vanished (a crash between fan-out inserts). A retry with a provider
    # that would RAISE if reached heals only the missing index — no re-bill.
    dbmod.db.table_turns.delete_one(
        {"project_id": PID, "kind": "riff_pitch", "payload.pitch_index": 1})
    assert len(_pitch_turns()) == 2
    heal_provider = FakeProvider([])  # zero scripts: any provider call -> IndexError
    _install(monkeypatch, heal_provider)
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)
    assert heal_provider.calls == []                       # no re-bill
    # the missing index is healed (a fresh row gets a new seq, so we assert the
    # index SET, not seq order — pitches are an unordered set of ≤3 alternatives).
    assert {p["payload"]["pitch_index"] for p in _pitch_turns()} == {0, 1, 2}
    healed = [p for p in _pitch_turns() if p["payload"]["pitch_index"] == 1][0]
    assert healed["payload"]["label"] == "B"


def test_pitches_crash_mid_fanout_persists_error_and_retry_heals(table_db, monkeypatch):
    real_append = table_service.append_ai_turn
    pitch_calls = {"n": 0}

    def flaky_append(*a, **k):
        if k.get("kind") == "riff_pitch":
            pitch_calls["n"] += 1
            if pitch_calls["n"] == 2:  # fail persisting the 2nd pitch row
                raise RuntimeError("db hiccup mid fan-out")
        return real_append(*a, **k)

    _install(monkeypatch, FakeProvider(_two_legs() + [
        _pitches(("A", "alpha"), ("B", "beta"), ("C", "gamma"))]))
    monkeypatch.setattr(table_service, "append_ai_turn", flaky_append)
    author = _seed_root()
    with pytest.raises(RuntimeError):
        table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                            project={}, persona_ctx=PCTX)

    # the mid-loop failure landed a DURABLE system error turn (the loop is now
    # inside the try) — before Group A it left none.
    systems = [t for t in table_service.list_turns(PID) if t["speaker"] == "system"]
    assert systems and systems[-1]["payload"].get("error") is True
    # the envelope is durable, so a retry heals the fan-out with NO provider call.
    monkeypatch.setattr(table_service, "append_ai_turn", real_append)
    heal_provider = FakeProvider([])
    _install(monkeypatch, heal_provider)
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)
    assert heal_provider.calls == []
    assert [p["payload"]["pitch_index"] for p in _pitch_turns()] == [0, 1, 2]


# --- Group K6: honest in-flight signal before the distill call ----------------


def test_pitches_leg_emits_inflight_signal_before_distill_call(table_db, monkeypatch):
    ctx = FakeCtx()
    snap = {}

    def on_call(idx):
        snap[idx] = list(ctx.events)  # events emitted so far, at THIS call

    _install(monkeypatch, FakeProvider(
        _two_legs() + [_pitches(("A", "alpha"))], on_call=on_call))
    author = _seed_root()
    table_riff.run_riff(ctx, PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    # call index 2 is the pitches distill call (2 legs + pitches, RIFF_ROUNDS=1);
    # at that moment a riff_pitch turn START must already have been emitted (the
    # desk shows "drafting a pitch…" instead of a hung gap during the call).
    pitch_starts = [d for (k, d) in snap[2]
                    if k == "turn" and d.get("kind") == "riff_pitch"
                    and d.get("state") == "start"]
    assert pitch_starts, "no in-flight pitch signal before the distill call"


# --- Group K4: riff legs + pitches strip [cite:] markers ----------------------


def test_riff_leg_and_pitch_citations_are_stripped_to_chips(table_db, monkeypatch):
    import app.services.table_pipeline as tp
    monkeypatch.setattr(tp, "_known_ids",
                        lambda pid, canon_block="": {"manuscript": {"b1"}})

    _install(monkeypatch, FakeProvider([
        FakeResp("Consider [cite:manuscript:b1] the pacing.", ledger_entry_id="l1"),
        FakeResp("writer r1", ledger_entry_id="l2"),
        _pitches(("A", "Open on [cite:manuscript:b1] the tide.")),
    ]))
    author = _seed_root()
    table_riff.run_riff(FakeCtx(), PID, author, {"mode": "riff"},
                        project={}, persona_ctx=PCTX)

    leg1 = _riffs()[0]
    assert "[cite:" not in leg1["text"]                          # marker stripped
    assert {(c["doc"], c["ref_id"]) for c in leg1["citations"]} == {("manuscript", "b1")}
    pitch = _pitch_turns()[0]
    assert "[cite:" not in pitch["text"] and "[cite:" not in pitch["payload"]["text"]
    assert pitch["citations"]                                     # chip attached
