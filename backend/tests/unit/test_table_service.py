"""Tests for table_service (GW3 Phase 1 "The Desk", Task 1).

The ``table_turns`` collection is the durable transcript of the desk: the
author's messages (and, in later phases, editor/writer/system turns). Seq is
allocated ATOMICALLY from a per-project ``table_meta`` counter — the same
find_one_and_update $inc idiom the jazz room uses for its turn seq — so two
concurrent appends can NEVER share a seq.

Unit-only: the global ``db`` is pointed at an in-memory mongomock database, so
these run without live MongoDB and make ZERO billed calls (table_service is a
pure data layer — no provider here).
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import mongomock
import pytest

from app.core.database import db

# ``table_db`` (the mongomock swap) is provided by tests/unit/conftest.py — a
# named, non-autouse fixture the desk test files request explicitly.

PID = "proj-1"


# --- model shape -------------------------------------------------------------


def test_table_turn_model_shape_and_defaults():
    from app.models.table import TableTurn

    turn = TableTurn(project_id=PID, seq=1, speaker="author", kind="text",
                     text="hello")
    assert turn.project_id == PID
    assert turn.seq == 1
    assert turn.speaker == "author"
    assert turn.kind == "text"
    assert turn.text == "hello"
    assert turn.quotes == []          # default empty
    assert turn.addressed is None     # default None
    assert isinstance(turn.id, str)   # generated id
    assert turn.created_at is not None


def test_table_turn_accepts_quotes_and_addressed():
    from app.models.table import TableTurn

    turn = TableTurn(
        project_id=PID, seq=2, speaker="author", kind="text", text="see this",
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "a line"}],
        addressed="both",
    )
    assert turn.quotes[0]["block_id"] == "b1"
    assert turn.addressed == "both"


# --- append + atomic seq -----------------------------------------------------


def test_append_author_turn_defaults_speaker_and_kind(table_db):
    from app.services import table_service as ts

    turn = ts.append_author_turn(PID, "first message", quotes=[], addressed=None)
    assert turn["speaker"] == "author"
    assert turn["kind"] == "text"
    assert turn["text"] == "first message"
    assert turn["project_id"] == PID
    assert "id" in turn and "_id" not in turn
    assert isinstance(turn["seq"], int)


def test_append_author_turn_seq_is_monotonic(table_db):
    from app.services import table_service as ts

    a = ts.append_author_turn(PID, "one", quotes=[], addressed=None)
    b = ts.append_author_turn(PID, "two", quotes=[], addressed=None)
    c = ts.append_author_turn(PID, "three", quotes=[], addressed=None)
    assert a["seq"] < b["seq"] < c["seq"]


def test_seq_atomic_under_concurrent_append(table_db, monkeypatch):
    """Two threads each append N turns; every assigned seq is UNIQUE — the atomic
    find_one_and_update $inc counter (never a read-then-write) is what makes that
    invariant real.

    Real MongoDB guarantees document-level atomicity for find_one_and_update;
    mongomock does not lock, so we wrap it in a lock to EMULATE the server-side
    guarantee. The test still bites: the lock covers a single find_one_and_update
    call, so a read-then-write seq (two separate ops) would still collide."""
    from app.services import table_service as ts

    lock = threading.Lock()
    raw = mongomock.collection.Collection.find_one_and_update

    def locked(self, *args, **kwargs):
        with lock:
            return raw(self, *args, **kwargs)

    monkeypatch.setattr(mongomock.collection.Collection,
                        "find_one_and_update", locked)

    n = 40

    def push(_i):
        return ts.append_author_turn(PID, "x", quotes=[], addressed=None)["seq"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        seqs = list(pool.map(push, range(2 * n)))

    assert len(seqs) == 2 * n
    assert len(set(seqs)) == 2 * n   # all unique — no shared seq


def test_duplicate_seq_retries_and_succeeds(table_db, monkeypatch):
    """If a seq collides against the unique (project_id, seq) index, the append
    re-allocates and retries (bounded) rather than raising — mirrors the Phase-0
    _insert_version_with_retry idiom."""
    from app.services import table_service as ts

    # Pre-insert a turn that squats seq that the counter will hand out first, so
    # the first insert attempt collides and forces a retry.
    ts.append_author_turn(PID, "seed", quotes=[], addressed=None)
    # Rewind the counter so the next allocation reuses an already-taken seq once.
    db.db.table_meta.update_one({"_id": PID}, {"$inc": {"turn_seq": -1}})

    turn = ts.append_author_turn(PID, "collides then retries", quotes=[],
                                 addressed=None)
    assert turn["text"] == "collides then retries"
    # both turns persisted with distinct seqs
    seqs = [t["seq"] for t in ts.list_turns(PID)]
    assert len(seqs) == len(set(seqs)) == 2


# --- reserve_seq + append_ai_turn (Phase 2, the table.turn pipeline) ----------


def test_reserve_seq_is_monotonic_and_distinct(table_db):
    from app.services import table_service as ts

    a = ts.reserve_seq(PID)
    b = ts.reserve_seq(PID)
    c = ts.reserve_seq(PID)
    assert a < b < c
    assert len({a, b, c}) == 3


def test_reserve_seq_self_heals_counter_below_stored_turns(table_db):
    """Skew: turns exist with seq ABOVE the meta counter (counter deleted/reset
    while turns remain). reserve_seq must never hand back a colliding seq — it
    fast-forwards the counter past the max stored seq and returns max+1 or higher."""
    from app.services import table_service as ts

    # Seed turns at seq 5 and 6, but leave the meta counter behind at 4 — so the
    # next $inc draws seq 5, which ALREADY belongs to a stored turn (real skew).
    for s in (5, 6):
        db.db.table_turns.insert_one({
            "_id": f"t-{s}", "project_id": PID, "seq": s, "speaker": "author",
            "kind": "text", "text": "x", "quotes": [], "addressed": None,
        })
    db.db.table_meta.update_one({"_id": PID}, {"$set": {"turn_seq": 4}}, upsert=True)

    seq = ts.reserve_seq(PID)
    assert seq >= 7  # strictly above the max stored seq (6)
    # and it does NOT collide with any stored turn
    existing = {t["seq"] for t in ts.list_turns(PID, limit=100)}
    assert seq not in existing


def test_append_ai_turn_persists_editor_with_citations_and_ledger(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(
        PID, seq=seq, speaker="editor", text="Nice opener.",
        citations=[{"doc": "canon", "ref_id": "F1"}],
        ledger_entry_id="led-1", job_id="job-1",
    )
    assert turn["speaker"] == "editor"
    assert turn["kind"] == "text"
    assert turn["seq"] == seq            # persisted under the PRE-RESERVED seq
    assert turn["text"] == "Nice opener."
    assert turn["citations"] == [{"doc": "canon", "ref_id": "F1"}]
    assert turn["ledger_entry_id"] == "led-1"
    assert turn["job_id"] == "job-1"
    assert "id" in turn and "_id" not in turn

    (listed,) = ts.list_turns(PID)
    assert listed["speaker"] == "editor"
    assert listed["citations"] == [{"doc": "canon", "ref_id": "F1"}]


# --- GW3.6 slice 3: hard-delete Clear the table chat ---

def test_clear_turns_hard_deletes_project_turns_only(table_db):
    from app.services import table_service as ts

    for msg in ("one", "two", "three"):
        ts.append_author_turn(PID, msg, quotes=[], addressed=None)
    other = "proj-other"
    ts.append_author_turn(other, "keep me", quotes=[], addressed=None)

    deleted = ts.clear_turns(PID)

    assert deleted == 3
    assert ts.list_turns(PID) == []          # the thread is empty → personas start fresh
    assert ts.list_turns_tail(PID) == []     # nothing enters the next prompt tail
    # A different project's transcript is untouched.
    assert [t["text"] for t in ts.list_turns(other)] == ["keep me"]


def test_clear_turns_also_removes_riff_envelopes_for_the_project(table_db):
    from app.services import table_service as ts

    ts.save_riff_pitches_envelope(PID, root_seq=1, segment=0,
                                  pitches=[{"text": "a"}], ledger_entry_id=None)
    assert ts.get_riff_pitches_envelope(PID, 1, 0) is not None

    ts.clear_turns(PID)

    assert ts.get_riff_pitches_envelope(PID, 1, 0) is None


def test_clear_turns_is_idempotent(table_db):
    from app.services import table_service as ts

    assert ts.clear_turns(PID) == 0          # empty thread → no-op success
    ts.append_author_turn(PID, "hi", quotes=[], addressed=None)
    assert ts.clear_turns(PID) == 1
    assert ts.clear_turns(PID) == 0          # second clear is a clean no-op


def test_append_ai_turn_persists_writer(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(PID, seq=seq, speaker="writer", text="A draft line.")
    assert turn["speaker"] == "writer"
    assert turn["citations"] == []       # default empty
    assert turn["ledger_entry_id"] is None


def test_append_ai_turn_rejects_author_speaker(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=seq, speaker="author", text="nope")


def test_append_ai_turn_rejects_invalid_citation(table_db):
    """Citations are validated through TableCitation (Group M): an unknown doc or
    an extra field is a ValueError before anything persists, so a malformed
    citation can never reach the store."""
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=seq, speaker="editor", text="hi",
                          citations=[{"doc": "bogusdoc", "ref_id": "x"}])

    seq2 = ts.reserve_seq(PID)
    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=seq2, speaker="editor", text="hi",
                          citations=[{"doc": "canon", "ref_id": "F1", "extra": "no"}])

    # Nothing persisted from the rejected calls.
    assert ts.list_turns(PID) == []


def test_append_ai_turn_accepts_all_citable_docs(table_db):
    from app.services import table_service as ts
    from app.services.table_citations import CITABLE_DOCS

    seq = ts.reserve_seq(PID)
    cites = [{"doc": d, "ref_id": f"r-{d}"} for d in CITABLE_DOCS]
    turn = ts.append_ai_turn(PID, seq=seq, speaker="editor", text="hi", citations=cites)
    assert turn["citations"] == cites


def test_append_ai_turn_raises_on_duplicate_reserved_seq(table_db):
    """A reserved seq colliding is a real bug, not a retry case — append_ai_turn
    RAISES DuplicateKeyError rather than re-allocating."""
    from pymongo.errors import DuplicateKeyError

    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    ts.append_ai_turn(PID, seq=seq, speaker="editor", text="first")
    with pytest.raises(DuplicateKeyError):
        ts.append_ai_turn(PID, seq=seq, speaker="writer", text="collides")


# --- Group B: payload + find_reply + get_turn (retry lifecycle) --------------


def test_append_ai_turn_stores_payload(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(PID, seq=seq, speaker="editor", text="hi",
                             payload={"reply_to": 1})
    assert turn["payload"] == {"reply_to": 1}
    (listed,) = ts.list_turns(PID)
    assert listed["payload"] == {"reply_to": 1}


def test_append_ai_turn_payload_defaults_empty(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(PID, seq=seq, speaker="writer", text="hi")
    assert turn["payload"] == {}


def test_find_reply_matches_speaker_and_reply_to(table_db):
    from app.services import table_service as ts

    e = ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="editor",
                          text="ed", payload={"reply_to": 7})
    ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="writer",
                      text="wr", payload={"reply_to": 7})

    found = ts.find_reply(PID, "editor", 7)
    assert found is not None and found["id"] == e["id"]
    # a different author seq has no editor reply
    assert ts.find_reply(PID, "editor", 99) is None


def test_find_reply_ignores_system_error_turns(table_db):
    """A durable-failure system turn must NOT count as a persona reply."""
    from app.services import table_service as ts

    ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="system",
                      text="AI service failed", payload={"error": True, "reply_to": 3})
    assert ts.find_reply(PID, "editor", 3) is None
    assert ts.find_reply(PID, "writer", 3) is None


def test_get_turn_returns_single_turn_or_none(table_db):
    from app.services import table_service as ts

    a = ts.append_author_turn(PID, "hello", quotes=[], addressed="editor")
    got = ts.get_turn(PID, a["seq"])
    assert got is not None
    assert got["seq"] == a["seq"]
    assert got["addressed"] == "editor"
    assert "id" in got and "_id" not in got
    # a seq that doesn't exist → None
    assert ts.get_turn(PID, 99999) is None


# --- list_turns --------------------------------------------------------------


def test_list_turns_ascending_and_after_seq_cursor(table_db):
    from app.services import table_service as ts

    a = ts.append_author_turn(PID, "one", quotes=[], addressed=None)
    b = ts.append_author_turn(PID, "two", quotes=[], addressed=None)
    c = ts.append_author_turn(PID, "three", quotes=[], addressed=None)

    all_turns = ts.list_turns(PID)
    assert [t["text"] for t in all_turns] == ["one", "two", "three"]
    assert [t["seq"] for t in all_turns] == sorted(t["seq"] for t in all_turns)

    # after_seq cursor: only turns with seq > a["seq"]
    after = ts.list_turns(PID, after_seq=a["seq"])
    assert [t["text"] for t in after] == ["two", "three"]
    assert all(t["seq"] > a["seq"] for t in after)

    # after the last -> empty
    assert ts.list_turns(PID, after_seq=c["seq"]) == []


def test_list_turns_project_scoped(table_db):
    from app.services import table_service as ts

    ts.append_author_turn(PID, "mine", quotes=[], addressed=None)
    ts.append_author_turn("other-proj", "theirs", quotes=[], addressed=None)

    mine = ts.list_turns(PID)
    assert [t["text"] for t in mine] == ["mine"]
    assert all(t["project_id"] == PID for t in mine)


def test_list_turns_respects_limit(table_db):
    from app.services import table_service as ts

    for i in range(5):
        ts.append_author_turn(PID, f"m{i}", quotes=[], addressed=None)

    limited = ts.list_turns(PID, limit=3)
    assert len(limited) == 3
    # capped from the ascending front
    assert [t["text"] for t in limited] == ["m0", "m1", "m2"]


def test_list_turns_empty_for_fresh_project(table_db):
    from app.services import table_service as ts

    assert ts.list_turns("never-touched") == []


# --- Group D: list_turns_tail (bounded recent window, ascending) --------------


def test_list_turns_tail_returns_newest_n_ascending(table_db):
    from app.services import table_service as ts

    for i in range(10):
        ts.append_author_turn(PID, f"m{i}", quotes=[], addressed=None)

    tail = ts.list_turns_tail(PID, limit=3)
    # newest 3 turns, returned oldest→newest (ascending seq)
    assert [t["text"] for t in tail] == ["m7", "m8", "m9"]
    seqs = [t["seq"] for t in tail]
    assert seqs == sorted(seqs)


def test_list_turns_tail_under_limit_returns_all_ascending(table_db):
    from app.services import table_service as ts

    for i in range(3):
        ts.append_author_turn(PID, f"m{i}", quotes=[], addressed=None)
    tail = ts.list_turns_tail(PID, limit=40)
    assert [t["text"] for t in tail] == ["m0", "m1", "m2"]


def test_list_turns_tail_empty_for_fresh_project(table_db):
    from app.services import table_service as ts

    assert ts.list_turns_tail("never-touched") == []


# --- validation --------------------------------------------------------------


@pytest.mark.parametrize("bad", ["", "   ", "\n\t "])
def test_blank_text_rejected(table_db, bad):
    from app.services import table_service as ts

    with pytest.raises(ValueError):
        ts.append_author_turn(PID, bad, quotes=[], addressed=None)


def test_too_many_quotes_rejected(table_db):
    from app.services import table_service as ts

    quotes = [{"doc": "m", "block_id": None, "text": "q"} for _ in range(9)]
    with pytest.raises(ValueError):
        ts.append_author_turn(PID, "ok", quotes=quotes, addressed=None)


def test_eight_quotes_allowed(table_db):
    from app.services import table_service as ts

    quotes = [{"doc": "m", "block_id": None, "text": "q"} for _ in range(8)]
    turn = ts.append_author_turn(PID, "ok", quotes=quotes, addressed=None)
    assert len(turn["quotes"]) == 8


def test_overlong_quote_text_rejected(table_db):
    from app.services import table_service as ts

    quotes = [{"doc": "m", "block_id": None, "text": "x" * 2001}]
    with pytest.raises(ValueError):
        ts.append_author_turn(PID, "ok", quotes=quotes, addressed=None)


def test_quote_text_at_cap_allowed(table_db):
    from app.services import table_service as ts

    quotes = [{"doc": "m", "block_id": None, "text": "x" * 2000}]
    turn = ts.append_author_turn(PID, "ok", quotes=quotes, addressed=None)
    assert len(turn["quotes"][0]["text"]) == 2000


# --- Group I.2: aware-UTC created_at -----------------------------------------


def test_created_at_naive_in_store_reads_out_aware_utc(table_db):
    """Mongo returns NAIVE datetimes; list_turns normalizes them to aware UTC so
    the wire ISO string carries +00:00 (never an ambiguous, tz-less timestamp)."""
    from datetime import datetime, timezone

    from app.services import table_service as ts

    # simulate a real-Mongo naive-datetime store by inserting directly
    naive = datetime(2026, 1, 2, 3, 4, 5)  # tzinfo is None
    assert naive.tzinfo is None
    db.db.table_turns.insert_one({
        "_id": "t-naive", "project_id": PID, "seq": 1, "speaker": "author",
        "kind": "text", "text": "hi", "quotes": [], "addressed": None,
        "created_at": naive,
    })

    (turn,) = ts.list_turns(PID)
    assert turn["created_at"].tzinfo is not None
    assert turn["created_at"].utcoffset() == timezone.utc.utcoffset(None)


def test_created_at_echo_matches_list_representation(table_db):
    """The POST-echo path and the GET-list path emit an identical aware-UTC
    created_at for the same stored turn."""
    from app.services import table_service as ts

    echoed = ts.append_author_turn(PID, "same turn", quotes=[], addressed=None)
    (listed,) = ts.list_turns(PID)
    assert echoed["created_at"] == listed["created_at"]
    assert echoed["created_at"].tzinfo is not None


# --- R2 (P4 deferral): DecidablePayload lifecycle base ------------------------


def test_decidable_payload_base():
    """The four decideable slips share a ``DecidablePayload`` base carrying
    ``state`` + ``decided_at`` + ``extra='forbid'``; each keeps its EXACT current
    field set and serialized output (behavior-preserving). Letter is NOT
    decideable and does not inherit."""
    from pydantic import ValidationError as _VErr

    from app.models.table import (
        AnchorPayload,
        AppendProposalPayload,
        DecidablePayload,
        FactPayload,
        LetterPayload,
        ProposalPayload,
    )

    for cls in (ProposalPayload, AppendProposalPayload, FactPayload, AnchorPayload):
        assert issubclass(cls, DecidablePayload)
        assert "state" in cls.model_fields and "decided_at" in cls.model_fields
        assert cls.model_config.get("extra") == "forbid"
    # letter has no decision lifecycle — stays a plain payload
    assert not issubclass(LetterPayload, DecidablePayload)

    # Snapshot today's serialized output per kind — round-trip must be identical.
    assert ProposalPayload(
        label="L", block_id="b1", start=0, end=3,
        matched_text="abc", new_text="xyz", reply_to=2,
    ).model_dump(exclude_none=True) == {
        "label": "L", "block_id": "b1", "start": 0, "end": 3,
        "matched_text": "abc", "new_text": "xyz", "state": "pending",
        "reply_to": 2,
    }
    assert AppendProposalPayload(
        label="L", new_blocks=["p1", "p2"], reply_to=2,
    ).model_dump(exclude_none=True) == {
        "label": "L", "new_blocks": ["p1", "p2"], "state": "pending",
        "reply_to": 2,
    }
    assert FactPayload(fact_id="f1").model_dump(exclude_none=True) == {
        "fact_id": "f1", "state": "proposed",
    }
    assert AnchorPayload(anchor_id="a1").model_dump(exclude_none=True) == {
        "anchor_id": "a1", "state": "proposed",
    }

    # extra="forbid" still enforced through the inherited config
    with pytest.raises(_VErr):
        ProposalPayload(
            label="L", block_id="b1", start=0, end=3,
            matched_text="abc", new_text="xyz", reply_to=2, bogus=1,
        )
    # gate-family vs proposal-family state enums stay distinct
    with pytest.raises(_VErr):
        FactPayload(fact_id="f1", state="applied")   # proposal-only state
    with pytest.raises(_VErr):
        ProposalPayload(
            label="L", block_id="b1", start=0, end=3,
            matched_text="abc", new_text="xyz", reply_to=2, state="approved",
        )


# --- P4 Task 6: riff turn payloads -------------------------------------------


def test_riff_payload_validates_and_forbids_extras(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(PID, seq=seq, speaker="editor", text="a riff line",
                             kind="riff", payload={"reply_to": 3, "segment": 1,
                                                   "leg": 2})
    assert turn["kind"] == "riff"
    assert turn["payload"] == {"reply_to": 3, "segment": 1, "leg": 2}
    # extra field forbidden
    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="editor", text="x",
                          kind="riff",
                          payload={"reply_to": 3, "segment": 1, "leg": 2, "x": 1})
    # missing required field forbidden
    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="editor", text="x",
                          kind="riff", payload={"reply_to": 3, "segment": 1})


def test_riff_pitch_payload_validates_state_and_shape(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(
        PID, seq=seq, speaker="editor", text="",
        kind="riff_pitch",
        payload={"label": "Cooler open", "text": "Start on the tide going out.",
                 "reply_to": 3, "segment": 1})
    p = turn["payload"]
    assert p["label"] == "Cooler open" and p["reply_to"] == 3 and p["segment"] == 1
    assert p["state"] == "pending"                    # default
    assert "decided_at" not in p and "proposal_seq" not in p   # exclude_none


@pytest.mark.parametrize("bad", [
    {"label": "L", "text": "t", "reply_to": 3, "segment": 1, "state": "applied"},  # proposal-only state
    {"label": "L", "text": "t", "reply_to": 3, "segment": 1, "state": "approved"}, # gate-only state
    {"label": "L", "text": "t", "reply_to": 3},                                    # missing segment
    {"label": "L", "text": "t", "reply_to": 3, "segment": 1, "x": 1},              # extra field
])
def test_riff_pitch_bad_shapes_rejected(table_db, bad):
    from app.services import table_service as ts

    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="editor",
                          text="", kind="riff_pitch", payload=bad)


# --- Phase 3 Task 1: typed turn-kind payloads --------------------------------
#
# Structured turn kinds (proposal/append_proposal/letter/fact/anchor) validate
# their payload through a per-kind pydantic model at append_ai_turn — a bad shape
# is a ValueError before any write (never a stored malformed row). Text/divider
# turns keep their opaque free-dict payload (regression).


def _proposal_payload(**over):
    base = {
        "label": "Tighten this line",
        "block_id": "b1",
        "start": 0,
        "end": 5,
        "matched_text": "hello",
        "new_text": "Hello,",
        "state": "pending",
        "reply_to": 3,
    }
    base.update(over)
    return base


def test_proposal_kind_validates_and_roundtrips(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(PID, seq=seq, speaker="writer", text="",
                             kind="proposal", payload=_proposal_payload())
    assert turn["kind"] == "proposal"
    p = turn["payload"]
    assert p["label"] == "Tighten this line"
    assert p["block_id"] == "b1" and p["start"] == 0 and p["end"] == 5
    assert p["matched_text"] == "hello" and p["new_text"] == "Hello,"
    assert p["state"] == "pending" and p["reply_to"] == 3
    # not-yet-decided fields are absent at creation (exclude_none), never null-noise
    assert "decided_at" not in p and "applied_span" not in p
    (listed,) = [t for t in ts.list_turns(PID) if t["kind"] == "proposal"]
    assert listed["payload"] == p


@pytest.mark.parametrize("bad", [
    {},                                              # missing everything
    _proposal_payload(state="bogus"),                # invalid state enum
    _proposal_payload(start=-1),                     # negative offset
    _proposal_payload(end=2, start=5),               # end < start
    {**_proposal_payload(), "extra_field": 1},       # extra field forbidden
])
def test_proposal_payload_bad_shapes_rejected(table_db, bad):
    from app.services import table_service as ts

    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="writer",
                          text="", kind="proposal", payload=bad)


def test_append_proposal_kind_validates(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    turn = ts.append_ai_turn(
        PID, seq=seq, speaker="writer", text="", kind="append_proposal",
        payload={"label": "Continue", "new_blocks": ["Para one.", "Para two."],
                 "state": "pending", "reply_to": 4},
    )
    assert turn["payload"]["new_blocks"] == ["Para one.", "Para two."]
    assert turn["payload"]["state"] == "pending"


@pytest.mark.parametrize("bad", [
    {"label": "x", "new_blocks": [], "reply_to": 1},          # empty block list
    {"label": "x", "reply_to": 1},                            # missing new_blocks
    {"label": "x", "new_blocks": ["a"] * 99, "reply_to": 1},  # over the cap
])
def test_append_proposal_bad_shapes_rejected(table_db, bad):
    from app.services import table_service as ts

    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="writer",
                          text="", kind="append_proposal", payload=bad)


def test_letter_fact_anchor_kinds_validate(table_db):
    from app.services import table_service as ts

    lt = ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="editor",
                           text="", kind="letter", payload={"review_id": "rev-9"})
    assert lt["payload"] == {"review_id": "rev-9"}

    ft = ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="system",
                           text="", kind="fact",
                           payload={"fact_id": "f-1", "state": "proposed"})
    assert ft["payload"]["fact_id"] == "f-1"
    assert ft["payload"]["state"] == "proposed"

    at = ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="system",
                           text="", kind="anchor",
                           payload={"anchor_id": "a-1"})
    assert at["payload"]["anchor_id"] == "a-1"
    assert at["payload"]["state"] == "proposed"  # defaulted


@pytest.mark.parametrize("kind,bad", [
    ("letter", {}),                                    # missing review_id
    ("letter", {"review_id": "r", "extra": 1}),        # extra field
    ("fact", {"state": "proposed"}),                   # missing fact_id
    ("fact", {"fact_id": "f", "state": "bogus"}),      # bad state
    ("anchor", {"state": "approved"}),                 # missing anchor_id
])
def test_structured_kind_bad_shapes_rejected(table_db, kind, bad):
    from app.services import table_service as ts

    with pytest.raises(ValueError):
        ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="system",
                          text="", kind=kind, payload=bad)


def test_text_kind_payload_stays_opaque(table_db):
    """Text/divider turns keep their free-dict payload — no per-kind schema."""
    from app.services import table_service as ts

    turn = ts.append_ai_turn(PID, seq=ts.reserve_seq(PID), speaker="system",
                             text="failed", kind="text",
                             payload={"error": True, "reply_to": 3, "anything": [1]})
    assert turn["payload"] == {"error": True, "reply_to": 3, "anything": [1]}


# --- Phase 3 Task 3: decide_proposal atomic claim ----------------------------


def _seed_proposal(ts, state="pending", **over):
    seq = ts.reserve_seq(PID)
    payload = {"label": "L", "block_id": "b1", "start": 0, "end": 3,
               "matched_text": "cat", "new_text": "feline", "state": state,
               "reply_to": 1}
    payload.update(over)
    ts.append_ai_turn(PID, seq=seq, speaker="writer", text="", kind="proposal",
                      ledger_entry_id="led-x", payload=payload)
    return seq


def test_decide_proposal_accept_claims_and_transitions(table_db):
    from app.services import table_service as ts

    seq = _seed_proposal(ts)
    claimed = ts.decide_proposal(PID, seq, "accept",
                                 set_extra={"payload.applied_span": {"block_id": "b1"}})
    # returns the POST-update turn (review M) — the endpoint responds with it
    assert claimed is not None and claimed["payload"]["state"] == "applied"
    after = ts.get_turn(PID, seq)
    assert after["payload"]["state"] == "applied"
    assert after["payload"]["applied_span"] == {"block_id": "b1"}
    assert after["payload"].get("decided_at") is not None


def test_decide_proposal_second_decision_returns_none(table_db):
    from app.services import table_service as ts

    seq = _seed_proposal(ts)
    assert ts.decide_proposal(PID, seq, "accept") is not None
    # already applied -> no longer claimable (409 at the router)
    assert ts.decide_proposal(PID, seq, "decline") is None


def test_decide_proposal_accept_decline_mutually_exclusive_under_race(table_db):
    """Concurrent accept + decline: EXACTLY one claims, the other gets None."""
    from app.services import table_service as ts

    seq = _seed_proposal(ts)
    results = {}
    barrier = threading.Barrier(2)

    def _go(action):
        barrier.wait()
        results[action] = ts.decide_proposal(PID, seq, action)

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(_go, "accept")
        f2 = ex.submit(_go, "decline")
        f1.result(); f2.result()

    winners = [a for a, r in results.items() if r is not None]
    assert len(winners) == 1  # exactly one decision won
    final = ts.get_turn(PID, seq)["payload"]["state"]
    assert final == {"accept": "applied", "decline": "declined"}[winners[0]]


def test_reopen_proposal_rolls_applied_back_to_pending(table_db):
    from app.services import table_service as ts

    seq = _seed_proposal(ts)
    ts.decide_proposal(PID, seq, "accept",
                       set_extra={"payload.applied_span": {"block_id": "b1"}})
    reopened = ts.reopen_proposal(PID, seq, stale=True)
    assert reopened is not None
    after = ts.get_turn(PID, seq)["payload"]
    assert after["state"] == "pending"
    assert after["stale"] is True
    assert "decided_at" not in after and "applied_span" not in after
    # reopen only touches an APPLIED slip — a pending one is a no-op
    assert ts.reopen_proposal(PID, seq) is None


def test_reopen_cannot_revive_a_declined_proposal(table_db):
    from app.services import table_service as ts

    seq = _seed_proposal(ts)
    ts.decide_proposal(PID, seq, "decline")
    # reopen is conditional on state=="applied" — a declined slip is untouched
    assert ts.reopen_proposal(PID, seq) is None
    assert ts.get_turn(PID, seq)["payload"]["state"] == "declined"


def test_record_proposal_result_only_on_applied(table_db):
    from app.services import table_service as ts

    seq = _seed_proposal(ts)
    # not applied yet -> no-op
    assert ts.record_proposal_result(PID, seq, {"appended_ids": ["x"]}) is None
    ts.decide_proposal(PID, seq, "accept")
    updated = ts.record_proposal_result(PID, seq, {"appended_ids": ["n1", "n2"]})
    assert updated["payload"]["appended_ids"] == ["n1", "n2"]


def test_decide_proposal_unknown_action_raises(table_db):
    from app.services import table_service as ts

    seq = _seed_proposal(ts)
    with pytest.raises(ValueError):
        ts.decide_proposal(PID, seq, "obliterate")


# --- claim_turn_dismissed (Phase 5, Binding 10) ------------------------------


def test_claim_turn_dismissed_flips_editor_text(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    ts.append_ai_turn(PID, seq=seq, speaker="editor", text="hi",
                      payload={"reply_to": 1})
    claimed = ts.claim_turn_dismissed(PID, seq)
    assert claimed is not None
    assert claimed["payload"]["state"] == "dismissed"
    assert claimed["payload"]["dismissed_at"] is not None
    # second dismiss claims nothing — already dismissed
    assert ts.claim_turn_dismissed(PID, seq) is None


def test_claim_turn_dismissed_flips_writer_text(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    ts.append_ai_turn(PID, seq=seq, speaker="writer", text="a draft")
    assert ts.claim_turn_dismissed(PID, seq)["payload"]["state"] == "dismissed"


def test_claim_turn_dismissed_flips_editor_letter(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    ts.append_ai_turn(PID, seq=seq, speaker="editor", text="", kind="letter",
                      payload={"review_id": "rev-1"})
    assert ts.claim_turn_dismissed(PID, seq)["payload"]["state"] == "dismissed"


def test_claim_turn_dismissed_rejects_proposal(table_db):
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    ts.append_ai_turn(PID, seq=seq, speaker="writer", text="", kind="proposal",
                      payload={"label": "T", "block_id": "b1", "start": 0, "end": 3,
                               "matched_text": "cat", "new_text": "tab",
                               "state": "pending", "reply_to": 1})
    assert ts.claim_turn_dismissed(PID, seq) is None


def test_claim_turn_dismissed_rejects_author_text(table_db):
    """Binding-10 guard: an author text turn (speaker='author') is NOT
    dismissable, even though it is kind='text'."""
    from app.services import table_service as ts

    author = ts.append_author_turn(PID, "hello")
    assert ts.claim_turn_dismissed(PID, author["seq"]) is None


def test_claim_turn_dismissed_rejects_system_error_text(table_db):
    """Binding-10 guard: a system error turn (speaker='system') is NOT
    dismissable, even though it is kind='text'."""
    from app.services import table_service as ts

    seq = ts.reserve_seq(PID)
    ts.append_ai_turn(PID, seq=seq, speaker="system", text="boom",
                      payload={"error": True, "reply_to": 1})
    assert ts.claim_turn_dismissed(PID, seq) is None


def test_claim_turn_dismissed_missing_seq_returns_none(table_db):
    from app.services import table_service as ts

    assert ts.claim_turn_dismissed(PID, 999) is None


# --- post-accept / canon-extract dedupe (GW3 P6 A4, hardened by review) ------
# The dedupe is an atomic CLAIM keyed on f"{ref}{content_hash}": one $addToSet
# both checks and reserves, so two concurrent jobs for the SAME text can't both
# bill (race-free) WITHOUT a coarse project-wide lock — distinct sections still
# run concurrently. A failed extraction releases its claim so a retry re-extracts.


def test_claim_post_accept_item_first_wins_second_skips(table_db):
    """For the SAME (ref, content_hash), exactly one caller wins the claim (and
    extracts); every other skips — no double bill, no project-wide lock."""
    from app.services import table_service as ts

    assert ts.claim_post_accept_item(PID, "block-9", "hashA") is True   # first wins
    assert ts.claim_post_accept_item(PID, "block-9", "hashA") is False  # already claimed


def test_claim_post_accept_item_edited_section_and_legacy_bare_ref(table_db):
    """A DIFFERENT content_hash for the same ref is a new key → it re-claims (an
    edited section re-extracts). A pre-A4 BARE ref in the set never blocks a
    composite claim — we accept a one-time re-bill rather than PERMANENTLY
    suppressing an edit (the bug the earlier bare-ref match introduced)."""
    from app.services import table_service as ts

    assert ts.claim_post_accept_item(PID, "block-9", "hashA") is True
    # edited text → new hash → re-claims (re-extracts), NOT deduped
    assert ts.claim_post_accept_item(PID, "block-9", "hashB") is True
    # a legacy bare ref present does NOT suppress a composite claim
    db.db.table_meta.update_one(
        {"_id": PID}, {"$addToSet": {"post_accept_done_refs": "legacy-block"}}, upsert=True)
    assert ts.claim_post_accept_item(PID, "legacy-block", "any-hash") is True


def test_unmark_post_accept_item_releases_claim_for_retry(table_db):
    """Releasing a claim after a FAILED extraction lets an identical re-submit
    re-claim and re-extract — a transient failure never permanently loses facts."""
    from app.services import table_service as ts

    assert ts.claim_post_accept_item(PID, "block-9", "hashA") is True
    assert ts.claim_post_accept_item(PID, "block-9", "hashA") is False  # held
    ts.unmark_post_accept_item(PID, "block-9", "hashA")
    assert ts.claim_post_accept_item(PID, "block-9", "hashA") is True   # re-claimable
