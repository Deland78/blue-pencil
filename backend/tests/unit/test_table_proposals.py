"""Tests for Writer proposal generation legs (GW3 Phase 3 "The Slips", Task 2).

A proposal request rides the ``table.turn`` pipeline: the author turn carries a
``payload.request`` and the Writer leg routes through ``table_proposals`` instead
of a prose reply. The provider factory is monkeypatched on the module, so NO unit
test makes a billed call. Uses the shared ``table_db`` mongomock fixture + the
desk fakes from conftest.
"""
from __future__ import annotations

import pytest

from app.services import table_proposals, table_service

from .conftest import FakeCtx, FakeProvider, FakeResp

PID = "proj-1"


def _install(monkeypatch, provider):
    monkeypatch.setattr(table_proposals, "get_provider",
                        lambda model="opus", effort="high", timeout=600: provider)


def _seed_manuscript(blocks):
    """Insert a manuscript document directly (block dicts need id/text/origin)."""
    from app.core.database import db

    db.db.documents.insert_one({
        "_id": "doc-1", "project_id": PID, "kind": "manuscript",
        "blocks": blocks, "word_count": sum(len((b.get("text") or "").split())
                                            for b in blocks),
    })


def _author_request(text, request, quotes=None):
    return table_service.append_author_turn(PID, text, quotes=quotes or [],
                                            addressed="writer", request=request)


_CTX = {"rules": [], "examples": [], "anchors": [], "canon": ""}


# --- GW3.2 Component 1b: proposal legs thread the writer substrate as prefix --


def test_span_proposal_passes_cache_prefix(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "Tighten", "new_text": "feline"}',
                 ledger_entry_id="led-p1"),
    ])
    _install(monkeypatch, provider)
    author = _author_request(
        "make this sharper", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    # the writer substrate is cached; the system arg is the persona/contract tail.
    assert provider.calls[0]["cache_prefix"]


def test_append_proposal_passes_cache_prefix(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "It was a dark night.", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "Continue", "new_blocks": ["The wind rose."]}',
                 ledger_entry_id="a1"),
    ])
    _install(monkeypatch, provider)
    author = _author_request("keep going", {"mode": "append"})
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "append"}, project={}, persona_ctx=_CTX)
    assert provider.calls[0]["cache_prefix"]


# --- (a) anchor resolution at creation; moved anchor => no provider call ------


def test_span_proposal_resolves_anchor_and_generates(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "Tighten", "new_text": "feline"}',
                 ledger_entry_id="led-p1"),
    ])
    _install(monkeypatch, provider)

    author = _author_request(
        "make this sharper", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}],
    )
    ctx = FakeCtx()
    out = table_proposals.run_proposal_turn(
        ctx, PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)

    assert len(provider.calls) == 1
    assert provider.calls[0]["workflow"] == "table.proposal"
    # ONE proposal turn, state pending, span + label + reply_to
    props = [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"]
    assert len(props) == 1
    p = props[0]["payload"]
    assert p["state"] == "pending"
    assert p["label"] == "Tighten"
    assert p["block_id"] == "b1"
    assert p["matched_text"] == "cat"
    assert p["new_text"] == "feline"
    assert p["reply_to"] == author["seq"]
    # start+end turn events carry kind="proposal"
    kinds = {e.get("kind") for e in ctx.turn_events()}
    assert kinds == {"proposal"}
    assert out["turns"] == [props[0]["seq"]]


def test_span_proposal_moved_anchor_no_provider_call(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "completely different prose now",
                       "origin": "writer"}])
    provider = FakeProvider([])  # must never be called
    _install(monkeypatch, provider)

    author = _author_request(
        "sharpen", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "the cat"}],
    )
    ctx = FakeCtx()
    out = table_proposals.run_proposal_turn(
        ctx, PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)

    assert provider.calls == []          # ZERO wasted spend on an unresolvable anchor
    assert out["moved"] is True
    assert out["turns"] == []
    # honest system turn, marked moved, no proposal turn
    sys_turns = [t for t in table_service.list_turns(PID) if t["speaker"] == "system"]
    assert len(sys_turns) == 1
    assert sys_turns[0]["payload"].get("moved") is True
    assert not [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"]


def test_ambiguous_anchor_no_provider_call(table_db, monkeypatch):
    # "sat" appears in two blocks -> resolve_anchor refuses (ambiguous) -> no call
    _seed_manuscript([
        {"id": "b1", "text": "the cat sat down", "origin": "writer"},
        {"id": "b2", "text": "the dog sat too", "origin": "writer"},
    ])
    provider = FakeProvider([])
    _install(monkeypatch, provider)

    author = _author_request(
        "x", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "sat"}],
    )
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    assert provider.calls == []
    assert out["moved"] is True


# --- (c) malformed envelope => bounded retry then durable system-error turn ---


def test_malformed_envelope_retries_once_then_system_error(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content="not json at all"),
        FakeResp(content='{"label": "x"}'),  # still missing new_text
    ])
    _install(monkeypatch, provider)

    author = _author_request(
        "sharpen", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}],
    )
    with pytest.raises(RuntimeError):
        table_proposals.run_proposal_turn(
            FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)

    # exactly ONE bounded retry (2 attempts), then a durable system-error turn
    assert len(provider.calls) == 2
    sys_turns = [t for t in table_service.list_turns(PID) if t["speaker"] == "system"]
    assert len(sys_turns) == 1
    assert sys_turns[0]["payload"].get("error") is True
    # no proposal turn persisted on failure
    assert not [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"]


# --- (d) allowed_tools=[] / max_turns=1 --------------------------------------


def test_proposal_call_locks_tools_and_single_turn(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "L", "new_text": "kitten"}', ledger_entry_id="l1"),
    ])
    _install(monkeypatch, provider)
    author = _author_request(
        "x", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    assert provider.calls[0]["allowed_tools"] == []
    assert provider.calls[0]["max_turns"] == 1


# --- (e) continue-from-here (append) -----------------------------------------


def test_append_proposal_generates_capped_blocks(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "It was a dark night.", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "Continue", '
                         '"new_blocks": ["The wind rose.", "She waited."]}',
                 ledger_entry_id="a1"),
    ])
    _install(monkeypatch, provider)

    author = _author_request("keep going", {"mode": "append"})
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "append"}, project={}, persona_ctx=_CTX)

    props = [t for t in table_service.list_turns(PID) if t["kind"] == "append_proposal"]
    assert len(props) == 1
    p = props[0]["payload"]
    assert p["state"] == "pending"
    assert p["new_blocks"] == ["The wind rose.", "She waited."]
    assert p["reply_to"] == author["seq"]
    assert out["turns"] == [props[0]["seq"]]


def test_append_empty_blocks_rejected_then_error(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "It was a dark night.", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "x", "new_blocks": []}'),
        FakeResp(content='{"label": "x", "new_blocks": ["   "]}'),  # all blank
    ])
    _install(monkeypatch, provider)
    author = _author_request("more", {"mode": "append"})
    with pytest.raises(RuntimeError):
        table_proposals.run_proposal_turn(
            FakeCtx(), PID, author, {"mode": "append"}, project={}, persona_ctx=_CTX)
    assert len(provider.calls) == 2


# --- (f) revise: new proposal + old marked superseded (atomic) ---------------


def test_revise_supersedes_old_and_posts_new(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    # first: an original proposal
    p1 = FakeProvider([FakeResp(content='{"label": "v1", "new_text": "feline"}',
                                ledger_entry_id="l1")])
    _install(monkeypatch, p1)
    a1 = _author_request("sharpen", {"mode": "proposal"},
                         quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, a1, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    orig = [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"][0]

    # revise it
    p2 = FakeProvider([FakeResp(content='{"label": "v2", "new_text": "the tabby"}',
                                ledger_entry_id="l2")])
    _install(monkeypatch, p2)
    a2 = _author_request(
        "warmer please",
        {"mode": "revise", "target_seq": orig["seq"], "feedback": "warmer please"})
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, a2, {"mode": "revise", "target_seq": orig["seq"],
                             "feedback": "warmer please"},
        project={}, persona_ctx=_CTX)

    turns = {t["seq"]: t for t in table_service.list_turns(PID)}
    # old proposal is superseded, pointing at the new one
    old = turns[orig["seq"]]
    assert old["payload"]["state"] == "superseded"
    assert old["payload"]["superseded_by"] == out["turns"][0]
    assert old["payload"].get("decided_at") is not None
    # new proposal is pending with the revised text
    new = turns[out["turns"][0]]
    assert new["kind"] == "proposal"
    assert new["payload"]["state"] == "pending"
    assert new["payload"]["new_text"] == "the tabby"
    assert new["payload"]["label"] == "v2"


def test_revise_on_already_decided_abandons(table_db, monkeypatch):
    """An APPLIED slip can't be revised (declined CAN, since review C2 — that
    path is covered by test_revise_accepts_declined_proposal)."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    p1 = FakeProvider([FakeResp(content='{"label": "v1", "new_text": "feline"}')])
    _install(monkeypatch, p1)
    a1 = _author_request("sharpen", {"mode": "proposal"},
                         quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, a1, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    orig = [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"][0]
    # simulate it already applied (a concurrent accept won)
    table_service.claim_proposal(PID, orig["seq"], {"payload.state": "applied"})

    p2 = FakeProvider([FakeResp(content='{"label": "v2", "new_text": "the tabby"}')])
    _install(monkeypatch, p2)
    a2 = _author_request("x", {"mode": "revise", "target_seq": orig["seq"]})
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, a2, {"mode": "revise", "target_seq": orig["seq"]},
        project={}, persona_ctx=_CTX)

    # abandoned: no new proposal, no provider call, honest system turn
    assert out["turns"] == []
    assert p2.calls == []
    assert any(t["speaker"] == "system" for t in table_service.list_turns(PID))


# --- dispatch + idempotence --------------------------------------------------


def test_pipeline_dispatches_request_to_proposal(table_db, monkeypatch):
    """run_table_turn routes an author turn with payload.request to the proposal
    generator (not the prose editor/writer legs)."""
    from app.services import table_pipeline

    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([FakeResp(content='{"label": "L", "new_text": "kitten"}',
                                      ledger_entry_id="l1")])
    monkeypatch.setattr(table_pipeline, "get_provider",
                        lambda model="opus", effort="high", timeout=600: provider)
    monkeypatch.setattr(table_proposals, "get_provider",
                        lambda model="opus", effort="high", timeout=600: provider)
    monkeypatch.setattr(table_pipeline, "load_persona_context",
                        lambda project, context_doc="manuscript": _CTX)

    author = _author_request(
        "x", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    out = table_pipeline.run_table_turn(FakeCtx(), PID, author["seq"], "writer")
    props = [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"]
    assert len(props) == 1
    assert out["turns"] == [props[0]["seq"]]


def test_retry_skips_already_generated_proposal(table_db, monkeypatch):
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([FakeResp(content='{"label": "L", "new_text": "kitten"}',
                                      ledger_entry_id="l1")])
    _install(monkeypatch, provider)
    author = _author_request(
        "x", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    # a retry with an EMPTY provider must not make a call (leg checkpoint)
    provider2 = FakeProvider([])
    _install(monkeypatch, provider2)
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    assert out.get("skipped") is True
    assert provider2.calls == []
    assert len([t for t in table_service.list_turns(PID) if t["kind"] == "proposal"]) == 1


# --- Group C (P3 review): revise lifecycle -----------------------------------


def _pending_proposal(monkeypatch, quote="cat", block="b1"):
    p1 = FakeProvider([FakeResp(content='{"label": "v1", "new_text": "feline"}',
                                ledger_entry_id="led-old")])
    _install(monkeypatch, p1)
    a1 = _author_request("sharpen", {"mode": "proposal"},
                         quotes=[{"doc": "manuscript", "block_id": block, "text": quote}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, a1, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    return [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"][-1]


def test_revise_generation_failure_leaves_old_slip_pending(table_db, monkeypatch):
    """C1: generate FIRST — a provider failure during revise must NOT strand the
    old slip superseded; it stays pending and a retry succeeds."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    orig = _pending_proposal(monkeypatch)

    bad = FakeProvider([FakeResp(content="garbage"), FakeResp(content="{}")])
    _install(monkeypatch, bad)
    a2 = _author_request("warmer", {"mode": "revise", "target_seq": orig["seq"],
                                    "feedback": "warmer"})
    with pytest.raises(RuntimeError):
        table_proposals.run_proposal_turn(
            FakeCtx(), PID, a2, {"mode": "revise", "target_seq": orig["seq"],
                                 "feedback": "warmer"},
            project={}, persona_ctx=_CTX)
    # the old slip is UNTOUCHED — still pending, not superseded
    assert table_service.get_turn(PID, orig["seq"])["payload"]["state"] == "pending"

    # retry with a working provider succeeds: old superseded, new pending
    good = FakeProvider([FakeResp(content='{"label": "v2", "new_text": "the tabby"}',
                                  ledger_entry_id="led-new")])
    _install(monkeypatch, good)
    a3 = _author_request("warmer again", {"mode": "revise", "target_seq": orig["seq"],
                                          "feedback": "warmer again"})
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, a3, {"mode": "revise", "target_seq": orig["seq"],
                             "feedback": "warmer again"},
        project={}, persona_ctx=_CTX)
    assert table_service.get_turn(PID, orig["seq"])["payload"]["state"] == "superseded"
    assert table_service.get_turn(PID, out["turns"][0])["payload"]["state"] == "pending"


def test_revise_accepts_declined_proposal(table_db, monkeypatch):
    """C2: Ask-again is real — a DECLINED slip can be revised (declined ->
    superseded), producing a fresh pending slip."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    orig = _pending_proposal(monkeypatch)
    table_service.decide_proposal(PID, orig["seq"], "decline")

    good = FakeProvider([FakeResp(content='{"label": "v2", "new_text": "the tabby"}')])
    _install(monkeypatch, good)
    a2 = _author_request("try again", {"mode": "revise", "target_seq": orig["seq"],
                                       "feedback": "try again"})
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, a2, {"mode": "revise", "target_seq": orig["seq"],
                             "feedback": "try again"},
        project={}, persona_ctx=_CTX)
    assert out["turns"], "revise of a declined slip must produce a new slip"
    assert table_service.get_turn(PID, orig["seq"])["payload"]["state"] == "superseded"


def test_revise_supports_append_proposal(table_db, monkeypatch):
    """C2: continue-from-here slips are revisable too — regenerate the
    continuation with the writer's feedback."""
    _seed_manuscript([{"id": "b1", "text": "It was a dark night.", "origin": "writer"}])
    p1 = FakeProvider([FakeResp(content='{"label": "C1", "new_blocks": ["The wind rose."]}',
                                ledger_entry_id="led-a1")])
    _install(monkeypatch, p1)
    a1 = _author_request("continue", {"mode": "append"})
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, a1, {"mode": "append"}, project={}, persona_ctx=_CTX)
    orig = [t for t in table_service.list_turns(PID) if t["kind"] == "append_proposal"][-1]

    p2 = FakeProvider([FakeResp(content='{"label": "C2", "new_blocks": ["The rain came."]}')])
    _install(monkeypatch, p2)
    a2 = _author_request("stormier", {"mode": "revise", "target_seq": orig["seq"],
                                      "feedback": "stormier"})
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, a2, {"mode": "revise", "target_seq": orig["seq"],
                             "feedback": "stormier"},
        project={}, persona_ctx=_CTX)
    assert table_service.get_turn(PID, orig["seq"])["payload"]["state"] == "superseded"
    new = table_service.get_turn(PID, out["turns"][0])
    assert new["kind"] == "append_proposal"
    assert new["payload"]["new_blocks"] == ["The rain came."]
    # the feedback + the old continuation reached the prompt
    assert "stormier" in p2.calls[0]["prompt"]
    assert "The wind rose." in p2.calls[0]["prompt"]


def test_supersede_records_dismissed_outcome_on_old_ledger_row(table_db, monkeypatch):
    """C3: superseding a slip settles its generation's ledger row (dismissed,
    reason superseded) — no orphaned unlabeled spend."""
    from app.core.database import db

    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    db.db.ledger_entries.insert_one({"_id": "led-old", "outcome_events": [],
                                     "outcome": None})
    orig = _pending_proposal(monkeypatch)
    assert orig["ledger_entry_id"] == "led-old"

    good = FakeProvider([FakeResp(content='{"label": "v2", "new_text": "the tabby"}')])
    _install(monkeypatch, good)
    a2 = _author_request("x", {"mode": "revise", "target_seq": orig["seq"],
                               "feedback": "x"})
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, a2, {"mode": "revise", "target_seq": orig["seq"],
                             "feedback": "x"},
        project={}, persona_ctx=_CTX)
    row = db.db.ledger_entries.find_one({"_id": "led-old"})
    events = row.get("outcome_events") or []
    assert any(e.get("action") == "dismissed" and e.get("reason") == "superseded"
               for e in events), events


# --- Group C4: envelope caps enforced inside the honest-error path -----------


def test_oversize_new_text_yields_durable_error_turn_not_crash(table_db, monkeypatch):
    """A 25k-char new_text violates the payload cap: the envelope validator must
    reject it (bounded retry), and exhaustion must land a durable system-error
    turn — never a raw crash after the billed call."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    big = "x" * 25000
    provider = FakeProvider([
        FakeResp(content='{"label": "L", "new_text": "' + big + '"}'),
        FakeResp(content='{"label": "L", "new_text": "' + big + '"}'),
    ])
    _install(monkeypatch, provider)
    author = _author_request(
        "x", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    with pytest.raises(RuntimeError):
        table_proposals.run_proposal_turn(
            FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    assert len(provider.calls) == 2  # one bounded retry
    sys_turns = [t for t in table_service.list_turns(PID) if t["speaker"] == "system"]
    assert len(sys_turns) == 1 and sys_turns[0]["payload"].get("error") is True
    assert not [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"]


def test_oversize_append_block_rejected_by_envelope_and_model(table_db, monkeypatch):
    from pydantic import ValidationError

    from app.models.table import MAX_APPEND_BLOCK_CHARS, AppendProposalPayload

    # model-level cap
    with pytest.raises(ValidationError):
        AppendProposalPayload(label="L",
                              new_blocks=["y" * (MAX_APPEND_BLOCK_CHARS + 1)],
                              reply_to=1)
    # envelope-level cap: oversize block -> retry -> durable error
    _seed_manuscript([{"id": "b1", "text": "It was a dark night.", "origin": "writer"}])
    big = "y" * (MAX_APPEND_BLOCK_CHARS + 1)
    provider = FakeProvider([
        FakeResp(content='{"label": "C", "new_blocks": ["' + big + '"]}'),
        FakeResp(content='{"label": "C", "new_blocks": ["' + big + '"]}'),
    ])
    _install(monkeypatch, provider)
    author = _author_request("more", {"mode": "append"})
    with pytest.raises(RuntimeError):
        table_proposals.run_proposal_turn(
            FakeCtx(), PID, author, {"mode": "append"}, project={}, persona_ctx=_CTX)
    assert len(provider.calls) == 2


# --- Group G: [cite:] markers must never leak into applied manuscript prose ---
#
# Chat legs (table_pipeline) and riff legs (table_riff) strip [cite:doc:id]
# markers before persisting; the proposal/append legs did NOT, so a marker rode
# the pending slip's new_text/new_blocks and was written verbatim into the
# manuscript body on Accept (apply_span / append_ai_blocks are raw text writers).
# Strip at generation time inside the envelope validators — the smallest surface.


def test_span_proposal_strips_cite_markers_from_new_text(table_db, monkeypatch):
    """A [cite:...] marker in a span proposal's new_text is stripped before it is
    persisted (so Accept can't write it into the manuscript body)."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "Tighten", '
                         '"new_text": "the feline [cite:canon:f1] sat"}',
                 ledger_entry_id="led-p1"),
    ])
    _install(monkeypatch, provider)
    author = _author_request(
        "sharpen", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    p = [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"][0]["payload"]
    assert "[cite" not in p["new_text"]
    assert p["new_text"] == "the feline sat"     # marker gone, doubled space tidied


def test_append_proposal_strips_cite_markers_from_blocks(table_db, monkeypatch):
    """[cite:...] markers in append new_blocks are stripped per paragraph before
    they are persisted."""
    _seed_manuscript([{"id": "b1", "text": "It was a dark night.", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "Continue", "new_blocks": '
                         '["The wind rose [cite:manuscript:b1] again.", '
                         '"She [cite:canon:f2] waited."]}',
                 ledger_entry_id="a1"),
    ])
    _install(monkeypatch, provider)
    author = _author_request("keep going", {"mode": "append"})
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "append"}, project={}, persona_ctx=_CTX)
    p = [t for t in table_service.list_turns(PID)
         if t["kind"] == "append_proposal"][0]["payload"]
    assert all("[cite" not in b for b in p["new_blocks"])
    assert p["new_blocks"] == ["The wind rose again.", "She waited."]


def test_revise_span_strips_cite_markers(table_db, monkeypatch):
    """The revise leg rides the same span validator, so it strips too."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    orig = _pending_proposal(monkeypatch)
    good = FakeProvider([
        FakeResp(content='{"label": "v2", "new_text": "a tabby [cite:canon:f9] dozed"}'),
    ])
    _install(monkeypatch, good)
    a2 = _author_request("warmer", {"mode": "revise", "target_seq": orig["seq"],
                                    "feedback": "warmer"})
    out = table_proposals.run_proposal_turn(
        FakeCtx(), PID, a2, {"mode": "revise", "target_seq": orig["seq"],
                             "feedback": "warmer"},
        project={}, persona_ctx=_CTX)
    new = table_service.get_turn(PID, out["turns"][0])["payload"]
    assert "[cite" not in new["new_text"]
    assert new["new_text"] == "a tabby dozed"


def test_marker_free_new_text_is_left_byte_identical(table_db, monkeypatch):
    """Prose with NO marker is persisted verbatim — the strip must not reflow a
    writer's intentional spacing when there's nothing to strip (the [cite guard)."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "L", "new_text": "a calm  deliberate edit"}',
                 ledger_entry_id="l1"),
    ])
    _install(monkeypatch, provider)
    author = _author_request(
        "x", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    p = [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"][0]["payload"]
    assert p["new_text"] == "a calm  deliberate edit"   # double space preserved


def test_span_all_marker_new_text_retries_not_silent_delete(table_db, monkeypatch):
    """A span reply that is ONLY a citation marker strips to empty — that must
    retry (bounded) and land a durable error, NOT persist as a silent 'delete the
    selection' proposal (parity with the append leg, which rejects all-empty)."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "x", "new_text": "[cite:manuscript:b1]"}'),
        FakeResp(content='{"label": "x", "new_text": "[cite:canon:f1]"}'),
    ])
    _install(monkeypatch, provider)
    author = _author_request(
        "sharpen", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    with pytest.raises(RuntimeError):
        table_proposals.run_proposal_turn(
            FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    assert len(provider.calls) == 2      # bounded retry, then honest error turn
    assert not [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"]


def test_bracketed_non_marker_prose_left_byte_identical(table_db, monkeypatch):
    """Prose containing the literal '[cite' WITHOUT a real ':'-delimited marker
    (e.g. '[cite needed]') is untouched — every strip pattern requires '[cite:',
    so the guard keys on that and never reflows such prose."""
    _seed_manuscript([{"id": "b1", "text": "the cat sat on the mat", "origin": "writer"}])
    provider = FakeProvider([
        FakeResp(content='{"label": "L", '
                         '"new_text": "the note said [cite needed]  here"}',
                 ledger_entry_id="l1"),
    ])
    _install(monkeypatch, provider)
    author = _author_request(
        "x", {"mode": "proposal"},
        quotes=[{"doc": "manuscript", "block_id": "b1", "text": "cat"}])
    table_proposals.run_proposal_turn(
        FakeCtx(), PID, author, {"mode": "proposal"}, project={}, persona_ctx=_CTX)
    p = [t for t in table_service.list_turns(PID) if t["kind"] == "proposal"][0]["payload"]
    assert p["new_text"] == "the note said [cite needed]  here"   # untouched


# --- Group E: concept-rooted Take must NOT mis-route into a span proposal ------


def test_first_manuscript_quote_concept_only_returns_none():
    """A quote chip that names a NON-manuscript doc (e.g. concept) must NOT be
    returned as a manuscript span target — no fallback to the first quote."""
    turn = {"quotes": [{"doc": "concept", "block_id": "c1", "text": "theme"}]}
    assert table_proposals._first_manuscript_quote(turn) is None


def test_first_manuscript_quote_prefers_manuscript_in_mixed():
    """With a mix, the manuscript quote is chosen (never the concept one)."""
    turn = {"quotes": [
        {"doc": "concept", "block_id": "c1", "text": "theme"},
        {"doc": "manuscript", "block_id": "b1", "text": "the cat sat"},
    ]}
    q = table_proposals._first_manuscript_quote(turn)
    assert q is not None and q["doc"] == "manuscript" and q["block_id"] == "b1"


def test_first_manuscript_quote_default_doc_is_manuscript():
    """A quote with no explicit doc still counts as manuscript (back-compat)."""
    turn = {"quotes": [{"block_id": "b1", "text": "the cat sat"}]}
    q = table_proposals._first_manuscript_quote(turn)
    assert q is not None and q["block_id"] == "b1"
