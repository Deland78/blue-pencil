"""Unit tests for backend/app/models/voice.py (Phase 5, task V0).

Voice anchors mirror canon's queue-gated fact lifecycle: manual anchors (the
writer's own prose) land approved on creation; system-proposed anchors land
proposed and must pass the Voice rail queue before they inject anywhere.
"""
from datetime import datetime

from app.models.voice import AnchorSource, AnchorStatus, VoiceAnchor


def test_voice_anchor_roundtrip_by_alias():
    anchor = VoiceAnchor(project_id="proj-1", text="The lighthouse kept its own counsel.")
    dumped = anchor.model_dump(by_alias=True)

    assert "_id" in dumped
    assert "id" not in dumped
    assert dumped["_id"] == anchor.id

    # populate_by_name=True means the alias-dumped dict round-trips back in.
    restored = VoiceAnchor(**dumped)
    assert restored.id == anchor.id
    assert restored.project_id == "proj-1"
    assert restored.text == "The lighthouse kept its own counsel."


def test_manual_anchor_defaults_approved():
    anchor = VoiceAnchor(project_id="proj-1", text="Some prose.")

    assert anchor.source == AnchorSource.MANUAL
    assert anchor.status == AnchorStatus.APPROVED
    assert anchor.digest == ""
    assert anchor.order == 0
    assert anchor.source_version is None
    assert anchor.source_quote is None
    assert anchor.ledger_entry_id is None
    assert isinstance(anchor.created_at, datetime)
    assert isinstance(anchor.updated_at, datetime)
    assert anchor.created_at.tzinfo is not None
    assert len(anchor.id) == 32


def test_proposed_anchor_status_proposed():
    anchor = VoiceAnchor(
        project_id="proj-1",
        text="Lifted from a recent draft.",
        source=AnchorSource.PROPOSED,
        status=AnchorStatus.PROPOSED,
        source_version=4,
        source_quote="Lifted from a recent draft.",
        ledger_entry_id="ledger-1",
    )

    assert anchor.source == AnchorSource.PROPOSED
    assert anchor.status == AnchorStatus.PROPOSED
    assert anchor.source_version == 4
    assert anchor.source_quote == "Lifted from a recent draft."
    assert anchor.ledger_entry_id == "ledger-1"


def test_anchor_status_and_source_enums():
    assert AnchorSource.MANUAL.value == "manual"
    assert AnchorSource.PROPOSED.value == "proposed"

    assert AnchorStatus.PROPOSED.value == "proposed"
    assert AnchorStatus.APPROVED.value == "approved"
    assert AnchorStatus.RETIRED.value == "retired"
    assert AnchorStatus.REJECTED.value == "rejected"


def test_rejection_reason_defaults_none_and_old_docs_deserialize():
    """rejection_reason is additive (V1 review fix #4): a pre-Phase-5 doc
    without the field deserializes with None; a reasoned reject round-trips."""
    old_doc = {
        "_id": "a" * 32, "project_id": "proj-1", "text": "Old prose.",
        "digest": "", "source": "manual", "status": "approved", "order": 0,
    }
    restored = VoiceAnchor(**old_doc)
    assert restored.rejection_reason is None

    rejected = VoiceAnchor(project_id="proj-1", text="Nope.",
                           source=AnchorSource.PROPOSED,
                           status=AnchorStatus.REJECTED,
                           rejection_reason="not my voice")
    assert VoiceAnchor(**rejected.model_dump(by_alias=True)).rejection_reason == \
        "not my voice"


def test_voice_anchor_mutable_defaults_not_shared():
    a = VoiceAnchor(project_id="proj-a", text="a")
    b = VoiceAnchor(project_id="proj-b", text="b")

    assert a.id != b.id
    assert a.text != b.text
