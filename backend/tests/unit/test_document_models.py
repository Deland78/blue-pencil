"""Tests for manuscript document + version models (Phase 1, FDD §2.2/§2.7/§6)."""
import pytest
from pydantic import ValidationError

from app.models.document import Block, DocVersion, ManuscriptDoc, Origin


def test_origin_accepts_legacy_ai_as_ai_draft():
    """Un-migrated documents stored origin="ai" must read without crashing;
    the legacy value coerces to the new AI_DRAFT split."""
    block = Block(origin="ai")
    assert block.origin == Origin.AI_DRAFT
    assert block.origin == "ai_draft"
    # the new split values pass through untouched
    assert Block(origin="ai_edit").origin == Origin.AI_EDIT
    assert Block(origin="writer").origin == Origin.WRITER


def test_block_job_id_optional():
    assert Block().job_id is None
    assert Block(job_id="job-123").job_id == "job-123"


def test_block_defaults_writer_paragraph():
    block = Block()
    assert block.type == "paragraph"
    assert block.origin == "writer"
    assert block.text == ""
    assert len(block.id) == 12


def test_heading_block_carries_level():
    block = Block(type="heading", level=2)
    assert block.type == "heading"
    assert block.level == 2


def test_version_number_must_be_positive():
    with pytest.raises(ValidationError):
        DocVersion(
            document_id="doc1",
            project_id="proj1",
            number=0,
            name="v0",
            blocks=[],
            word_count=0,
        )


def test_id_rehydrates_from_mongo_underscore_id():
    doc = ManuscriptDoc(**{"_id": "abc123", "project_id": "p"})
    assert doc.id == "abc123"

    version = DocVersion(
        **{
            "_id": "def456",
            "document_id": "doc1",
            "project_id": "p",
            "number": 1,
            "name": "v1",
            "blocks": [],
            "word_count": 0,
        }
    )
    assert version.id == "def456"


def test_heading_level_bounds():
    with pytest.raises(ValidationError):
        Block(type="heading", level=4)
    with pytest.raises(ValidationError):
        Block(type="heading", level=0)


def test_models_round_trip_via_model_dump():
    doc = ManuscriptDoc(
        project_id="proj1",
        blocks=[Block(text="Hello world"), Block(type="heading", level=1, text="Chapter One")],
        version_count=1,
        word_count=3,
    )
    dump = doc.model_dump()
    restored = ManuscriptDoc(**dump)
    assert restored.project_id == doc.project_id
    assert restored.blocks == doc.blocks
    assert restored.version_count == doc.version_count
    assert restored.word_count == doc.word_count
    assert restored.id == doc.id
