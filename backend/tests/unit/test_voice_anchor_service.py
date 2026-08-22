"""Tests for voice_anchor_service (Phase 5, Task V1 — voice-studio plan §2).

Queue-gated writes to the ``voice_anchors`` collection, mirroring canon's
fact lifecycle:
- MANUAL anchors (writer-pasted prose) land ``approved`` on creation — the text
  is the writer's own; only the one-line ``digest`` is model-derived (a cheap,
  best-effort call whose failure is non-fatal).
- SYSTEM anchors (``propose``) land ``proposed`` and must pass the Voice-rail
  queue (approve/reject only from ``proposed``; retire only from ``approved``).
- Only ``approved`` anchors are returned by the injection helper.

Unit-only: the global ``db`` is pointed at an in-memory mongomock database and
the provider factory is monkeypatched with a scripted fake, so no test bills.
"""
from __future__ import annotations

import json

import mongomock
import pytest

from app.core.database import db
from app.models.voice import AnchorSource, AnchorStatus


@pytest.fixture()
def voice_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("voice_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


PID = "proj-voice-1"


class FakeResp:
    def __init__(self, content="", is_error=False, ledger_entry_id=None):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = ledger_entry_id


class FakeProvider:
    """Pops a scripted FakeResp per chat() call; records call kwargs. A script
    entry that is an Exception is raised (models the transport blowing up)."""

    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls = []

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, allowed_tools=None, max_turns=None):
        self.calls.append({"prompt": prompt, "workflow": workflow,
                           "project_id": project_id, "job_id": job_id})
        resp = self.scripts.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp


def install_provider(monkeypatch, provider):
    from app.services import voice_anchor_service as vs
    monkeypatch.setattr(vs, "get_provider", lambda *a, **k: provider)
    return provider


class FakeCtx:
    def __init__(self, job_id="job-voice-1"):
        self.job_id = job_id


def digest_json(digest="Spare, clause-driven, wry."):
    return json.dumps({"digest": digest})


def propose_json(anchors):
    return json.dumps({"anchors": anchors})


def _seed_ledger_entry(voice_db, entry_id):
    voice_db.ledger_entries.insert_one(
        {"_id": entry_id, "outcome_events": [], "outcome": None})


def _seed_manuscript(voice_db, project_id, text):
    from app.services import document_service
    document_service.save_blocks(project_id, [{"id": "b1", "text": text}])


# --- manual anchor: lands approved, digest called ---------------------------


def test_add_manual_anchor_approved_and_digest_called(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    prov = install_provider(monkeypatch, FakeProvider([
        FakeResp(content=digest_json("Terse, image-forward."),
                 ledger_entry_id="led-dig"),
    ]))

    anchor = vs.add_manual_anchor(PID, "The rain came sideways off the sea.")

    assert anchor["status"] == AnchorStatus.APPROVED.value
    assert anchor["source"] == AnchorSource.MANUAL.value
    assert anchor["digest"] == "Terse, image-forward."
    # the digest call was made and attributed to voice.digest
    assert prov.calls and prov.calls[0]["workflow"] == "voice.digest"
    assert prov.calls[0]["project_id"] == PID


def test_digest_failure_non_fatal_anchor_still_approved(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    # transport blows up mid-digest — the anchor must still land approved.
    install_provider(monkeypatch, FakeProvider([RuntimeError("provider down")]))

    anchor = vs.add_manual_anchor(PID, "A cold light on the harbor.")

    assert anchor["status"] == AnchorStatus.APPROVED.value
    assert anchor["digest"] == ""


def test_digest_error_response_non_fatal(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    install_provider(monkeypatch, FakeProvider([
        FakeResp(content="", is_error=True)]))

    anchor = vs.add_manual_anchor(PID, "Nothing moved on the pier.")
    assert anchor["status"] == AnchorStatus.APPROVED.value
    assert anchor["digest"] == ""


# --- propose: system anchors land proposed with provenance ------------------


def test_propose_writes_proposed_anchors_with_source_span_and_ledger_id(
        voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "He counted the ways the day had failed him. "
                                    "Each one a small, exact defeat.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([
            {"text": "Each one a small, exact defeat.", "digest": "Clipped, tallying."},
            {"text": "He counted the ways the day had failed him.",
             "digest": "Interior, rueful."},
        ]), ledger_entry_id="led-prop"),
    ]))

    proposed = vs.propose_anchors(FakeCtx(), PID)

    assert len(proposed) == 2
    for a in proposed:
        assert a["status"] == AnchorStatus.PROPOSED.value
        assert a["source"] == AnchorSource.PROPOSED.value
        assert a["source_quote"]
        assert a["source_version"] is not None
        assert a["ledger_entry_id"] == "led-prop"
    # nothing injects yet — none are approved
    assert vs.approved_anchors(PID) == []


def test_propose_uses_voice_propose_workflow_and_job_id(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "The tide went out and did not come back.")
    prov = install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([{"text": "The tide went out and did not "
                                                 "come back.", "digest": "Flat dread."}]),
                 ledger_entry_id="led-p2")]))

    vs.propose_anchors(FakeCtx(job_id="j-77"), PID)
    assert prov.calls[0]["workflow"] == "voice.propose"
    assert prov.calls[0]["job_id"] == "j-77"


# --- guarded state machine --------------------------------------------------


def test_approve_only_from_proposed_else_409_none(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "Some prose to propose from.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([{"text": "Some prose to propose from.",
                                        "digest": "d"}]))]))
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]

    approved = vs.approve_anchor(proposed["id"])
    assert approved["status"] == AnchorStatus.APPROVED.value
    # re-approving an already-approved anchor is refused (lost race -> None -> 409)
    assert vs.approve_anchor(proposed["id"]) is None
    assert vs.approve_anchor("no-such-id") is None


def test_reject_only_from_proposed(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "Prose.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([{"text": "Prose.", "digest": "d"}]))]))
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]

    rejected = vs.reject_anchor(proposed["id"], reason="not my voice")
    assert rejected["status"] == AnchorStatus.REJECTED.value
    # cannot reject a non-proposed anchor
    assert vs.reject_anchor(proposed["id"]) is None
    # a manual (approved) anchor cannot be rejected either
    manual = vs.add_manual_anchor(PID, "My own words.")  # provider script empty ->
    # digest best-effort no-op is fine; approve state stands
    assert vs.reject_anchor(manual["id"]) is None


def test_retire_only_from_approved(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    install_provider(monkeypatch, FakeProvider([FakeResp(content=digest_json())]))
    manual = vs.add_manual_anchor(PID, "Live prose.")
    retired = vs.retire_anchor(manual["id"])
    assert retired["status"] == AnchorStatus.RETIRED.value
    # retiring again (now retired) is refused
    assert vs.retire_anchor(manual["id"]) is None


def test_approved_only_returned_by_approved_anchors_helper(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "Prose for a proposal.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=digest_json()),                       # manual digest
        FakeResp(content=propose_json([{"text": "Prose for a proposal.",
                                        "digest": "d"}])),      # propose
        FakeResp(content=digest_json()),                       # second manual digest
    ]))
    manual = vs.add_manual_anchor(PID, "Approved words.")
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]
    to_retire = vs.add_manual_anchor(PID, "Soon retired.")
    vs.retire_anchor(to_retire["id"])

    ids = {a["id"] for a in vs.approved_anchors(PID)}
    assert manual["id"] in ids
    assert proposed["id"] not in ids       # proposed excluded
    assert to_retire["id"] not in ids      # retired excluded


def test_reorder_and_edit_digest(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=digest_json("A")), FakeResp(content=digest_json("B"))]))
    a = vs.add_manual_anchor(PID, "First.")
    b = vs.add_manual_anchor(PID, "Second.")

    # reorder puts b before a
    vs.reorder(PID, [b["id"], a["id"]])
    ordered = vs.approved_anchors(PID)
    assert [x["id"] for x in ordered] == [b["id"], a["id"]]

    edited = vs.edit_digest(a["id"], "Rewritten digest.")
    assert edited["digest"] == "Rewritten digest."


def test_approve_appends_accepted_outcome_event_to_ledger(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_ledger_entry(voice_db, "led-app")
    _seed_manuscript(voice_db, PID, "Prose to lift.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([{"text": "Prose to lift.", "digest": "d"}]),
                 ledger_entry_id="led-app")]))
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]

    approved = vs.approve_anchor(proposed["id"])
    assert approved["status"] == AnchorStatus.APPROVED.value

    entry = voice_db.ledger_entries.find_one({"_id": "led-app"})
    assert len(entry["outcome_events"]) == 1
    event = entry["outcome_events"][0]
    assert event["anchor_id"] == proposed["id"]
    assert event["action"] == "accepted"
    assert entry["outcome"] == "accepted"


def test_reject_appends_rejected_outcome_event_to_ledger(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_ledger_entry(voice_db, "led-rej")
    _seed_manuscript(voice_db, PID, "Prose to lift.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([{"text": "Prose to lift.", "digest": "d"}]),
                 ledger_entry_id="led-rej")]))
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]

    vs.reject_anchor(proposed["id"], reason="off-voice")

    entry = voice_db.ledger_entries.find_one({"_id": "led-rej"})
    assert len(entry["outcome_events"]) == 1
    assert entry["outcome_events"][0]["action"] == "rejected"
    assert entry["outcome_events"][0]["reason"] == "off-voice"
    assert entry["outcome"] == "dismissed"


def test_ledger_failure_never_fails_the_decision(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "Prose to lift.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([{"text": "Prose to lift.", "digest": "d"}]),
                 ledger_entry_id="led-x")]))
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]

    def boom(*a, **k):
        raise RuntimeError("ledger down")
    monkeypatch.setattr(vs.ledger, "set_outcome", boom)

    approved = vs.approve_anchor(proposed["id"])
    assert approved is not None
    assert approved["status"] == AnchorStatus.APPROVED.value


def test_propose_skips_paraphrased_candidates_not_verbatim(voice_db, monkeypatch,
                                                           caplog):
    """Provenance is verified, never trusted: a candidate whose text is not a
    genuine substring of the manuscript (the model paraphrased) is SKIPPED —
    an unverifiable exemplar has no value in a voice store."""
    import logging as _logging
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID,
                     "The rain came sideways off the sea. Nobody watched it land.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([
            {"text": "The rain came sideways off the sea.", "digest": "Exact."},
            {"text": "Rain blew in sideways from the ocean.", "digest": "Paraphrase."},
        ]))]))

    with caplog.at_level(_logging.WARNING):
        proposed = vs.propose_anchors(FakeCtx(), PID)

    assert [a["text"] for a in proposed] == ["The rain came sideways off the sea."]
    assert any("not verbatim" in r.message for r in caplog.records)


def test_propose_accepts_whitespace_reflowed_quote(voice_db, monkeypatch):
    """Whitespace-collapsed containment (canon_extraction._quote_matches idiom):
    a reflowed-newline quote of otherwise-verbatim prose still verifies."""
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID,
                     "He counted the ways the day had failed him.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([
            {"text": "He counted the ways\nthe day had failed him.",
             "digest": "Reflowed."},
        ]))]))

    proposed = vs.propose_anchors(FakeCtx(), PID)
    assert len(proposed) == 1


def test_propose_empty_manuscript_returns_empty_without_billing(voice_db,
                                                                monkeypatch):
    """Zero-bill guard: nothing to propose from means no provider call at all."""
    from app.services import voice_anchor_service as vs

    prov = install_provider(monkeypatch, FakeProvider([]))  # any call would pop/fail
    assert vs.propose_anchors(FakeCtx(), PID) == []
    assert prov.calls == []


def test_reorder_refuses_stale_id_set(voice_db, monkeypatch):
    """A subset / unknown-id reorder means the client's view is stale: refuse
    (None) and change nothing (concept_service.reorder_beats idiom)."""
    from app.services import voice_anchor_service as vs

    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=digest_json("A")), FakeResp(content=digest_json("B"))]))
    a = vs.add_manual_anchor(PID, "First.")
    b = vs.add_manual_anchor(PID, "Second.")

    # subset (missing b) refused
    assert vs.reorder(PID, [a["id"]]) is None
    # unknown id refused
    assert vs.reorder(PID, [a["id"], "no-such-id"]) is None
    # order unchanged
    assert [x["id"] for x in vs.approved_anchors(PID)] == [a["id"], b["id"]]


def test_reorder_is_approved_only_surface(voice_db, monkeypatch):
    """Reorder renumbers APPROVED anchors only: a proposed anchor is neither
    required in the id list nor touched by the renumbering."""
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "Prose for a proposal.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=digest_json("A")),
        FakeResp(content=digest_json("B")),
        FakeResp(content=propose_json([{"text": "Prose for a proposal.",
                                        "digest": "d"}]))]))
    a = vs.add_manual_anchor(PID, "First.")
    b = vs.add_manual_anchor(PID, "Second.")
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]
    proposed_order_before = vs.get_anchor(proposed["id"])["order"]

    # approved-only list is the valid comparison set — succeeds without the
    # proposed id...
    reordered = vs.reorder(PID, [b["id"], a["id"]])
    assert [x["id"] for x in reordered] == [b["id"], a["id"]]
    # ...and the proposed anchor's order is untouched
    assert vs.get_anchor(proposed["id"])["order"] == proposed_order_before

    # including the proposed id makes the set mismatch -> refused
    assert vs.reorder(PID, [proposed["id"], b["id"], a["id"]]) is None


def test_reject_reason_survives_model_roundtrip(voice_db, monkeypatch):
    """rejection_reason is a declared VoiceAnchor field: round-tripping the
    stored doc through the model must not drop it."""
    from app.models.voice import VoiceAnchor
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "Prose to lift.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=propose_json([{"text": "Prose to lift.",
                                        "digest": "d"}]))]))
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]
    rejected = vs.reject_anchor(proposed["id"], reason="not my voice")

    model = VoiceAnchor(**rejected)
    assert model.rejection_reason == "not my voice"
    assert "rejection_reason" in model.model_dump()


def test_list_anchors_filters_by_status(voice_db, monkeypatch):
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "Prose for a proposal.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=digest_json()),
        FakeResp(content=propose_json([{"text": "Prose for a proposal.",
                                        "digest": "d"}]))]))
    manual = vs.add_manual_anchor(PID, "Approved words.")
    proposed = vs.propose_anchors(FakeCtx(), PID)[0]

    approved_list = vs.list_anchors(PID, status=AnchorStatus.APPROVED)
    proposed_list = vs.list_anchors(PID, status=AnchorStatus.PROPOSED)
    assert [a["id"] for a in approved_list] == [manual["id"]]
    assert [a["id"] for a in proposed_list] == [proposed["id"]]
    # no filter -> everything
    assert len(vs.list_anchors(PID)) == 2


def test_approve_appends_anchor_at_end_of_approved_order(voice_db, monkeypatch):
    """V1 advisory: an approved anchor lands at the END of the approved ordering
    (append-on-approval) — its order exceeds every already-approved anchor's,
    eliminating the proposed-time/approved duplicate-order collision."""
    from app.services import voice_anchor_service as vs

    _seed_manuscript(voice_db, PID, "First voice. Second voice.")
    install_provider(monkeypatch, FakeProvider([
        FakeResp(content=digest_json()),           # manual add digest
        FakeResp(content=propose_json([            # two proposed candidates
            {"text": "First voice.", "digest": "a"},
            {"text": "Second voice.", "digest": "b"},
        ])),
    ]))
    manual = vs.add_manual_anchor(PID, "My own approved words.")
    p1, p2 = vs.propose_anchors(FakeCtx(), PID)

    a1 = vs.approve_anchor(p1["id"])
    a2 = vs.approve_anchor(p2["id"])

    approved = vs.approved_anchors(PID)
    orders = {a["id"]: a["order"] for a in approved}
    # each newly-approved anchor's order is strictly greater than the manual one's
    assert orders[a1["id"]] > orders[manual["id"]]
    assert orders[a2["id"]] > orders[a1["id"]]
    # and the approved list is returned in that order
    assert [a["id"] for a in approved] == [manual["id"], a1["id"], a2["id"]]


# --- Group B (P3 review): AI prose never contaminates the voice store --------


def test_propose_source_excludes_ai_authored_blocks(voice_db, monkeypatch):
    """Voice anchors exemplify the WRITER's voice. Freshly applied/drafted AI
    blocks (origin ai_edit/ai_draft — e.g. a just-accepted proposal) must be
    excluded from the proposal source text: an AI sentence must neither reach
    the prompt nor verbatim-verify as an exemplar."""
    from app.services import voice_anchor_service as vs

    writer_line = "The tide went out and did not come back."
    ai_line = "A machine-made cadence the writer never typed."
    voice_db.documents.insert_one({
        "_id": "doc-b", "project_id": PID, "kind": "manuscript",
        "version_count": 1,
        "blocks": [
            {"id": "w1", "type": "paragraph", "origin": "writer", "text": writer_line},
            {"id": "a1", "type": "paragraph", "origin": "ai_edit", "text": ai_line},
            {"id": "a2", "type": "paragraph", "origin": "ai_draft",
             "text": "More machine prose appended by an accepted continuation."},
        ],
    })
    provider = FakeProvider([
        FakeResp(content=propose_json([
            {"text": ai_line, "digest": "counterfeit"},          # AI prose -> skipped
            {"text": writer_line, "digest": "genuine"},           # writer prose -> kept
        ]), ledger_entry_id="led-b"),
    ])
    install_provider(monkeypatch, provider)

    proposed = vs.propose_anchors(FakeCtx(), PID)

    # the prompt saw ONLY writer prose
    assert writer_line in provider.calls[0]["prompt"]
    assert ai_line not in provider.calls[0]["prompt"]
    assert "machine prose appended" not in provider.calls[0]["prompt"]
    # the AI-quoting candidate cannot verbatim-verify; the writer one lands
    assert [a["text"] for a in proposed] == [writer_line]


def test_propose_all_ai_manuscript_returns_empty_without_billing(voice_db, monkeypatch):
    """A manuscript whose prose is entirely AI-authored has nothing to propose
    from — zero provider calls (the zero-bill guard, origin-aware)."""
    from app.services import voice_anchor_service as vs

    voice_db.documents.insert_one({
        "_id": "doc-b2", "project_id": PID, "kind": "manuscript",
        "version_count": 1,
        "blocks": [
            {"id": "a1", "type": "paragraph", "origin": "ai_draft", "text": "AI only."},
        ],
    })
    provider = FakeProvider([])
    install_provider(monkeypatch, provider)
    assert vs.propose_anchors(FakeCtx(), PID) == []
    assert provider.calls == []
