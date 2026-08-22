"""Unit tests for backend/app/models/story.py (Phase 4, task J0)."""
from app.models.document import Block, Origin
from app.models.story import Beat, BeatStatus, ConceptDoc, split_paragraphs


def test_concept_doc_reuses_block_origin():
    block = Block(text="Once upon a time.", origin=Origin.AI_DRAFT, job_id="job-123")
    doc = ConceptDoc(project_id="proj-1", blocks=[block])

    assert isinstance(doc.blocks[0], Block)
    assert doc.blocks[0].origin == Origin.AI_DRAFT
    assert doc.blocks[0].job_id == "job-123"
    assert doc.kind == "concept"


def test_beat_defaults_status_idea():
    beat_a = Beat(title="The inciting incident")
    beat_b = Beat(title="The midpoint")

    assert beat_a.status == BeatStatus.IDEA
    assert len(beat_a.id) == 12
    int(beat_a.id, 16)
    assert beat_a.order == 0
    assert beat_a.expanded_job_ids == []

    # mutable defaults must not be shared across instances
    beat_a.expanded_job_ids.append("job-1")
    assert beat_b.expanded_job_ids == []
    assert beat_a.id != beat_b.id


def test_beat_kind_defaults_beat_and_accepts_scene():
    """Outline two-level field (GW3.5 A1): additive `kind`, default 'beat' so
    legacy Phase-4 rows (which were story beats) validate unchanged; 'scene' is
    explicit; an unknown level is rejected."""
    import pytest
    from pydantic import ValidationError

    assert Beat(title="a beat").kind == "beat"
    assert Beat(title="a scene", kind="scene").kind == "scene"
    # a legacy row dict with no `kind` validates via the default
    legacy = Beat.model_validate({"id": "x" * 12, "title": "legacy", "order": 0})
    assert legacy.kind == "beat"
    with pytest.raises(ValidationError):
        Beat(title="bad", kind="act")


def test_concept_block_rejects_embedded_newline_helper():
    multi = "First paragraph.\n\nSecond paragraph.\n\n\nThird paragraph."
    paragraphs = split_paragraphs(multi)

    assert paragraphs == ["First paragraph.", "Second paragraph.", "Third paragraph."]
    assert all("\n" not in p for p in paragraphs)

    single = "Just one paragraph, no breaks."
    assert split_paragraphs(single) == [single]

    assert split_paragraphs("   \n\n  \n  ") == []


def test_split_paragraphs_joins_soft_wrapped_lines_with_spaces():
    """Soft wrap (a single ``\\n`` inside a paragraph) joins with a SPACE — a
    blank line is what separates paragraphs (J4 carry-over from the J0 review).
    This is exactly why crystallize's prompt forbids markdown lists: list-shaped
    output (``- A\\n- B``) would flatten into ONE block here, not two."""
    assert split_paragraphs("a\nb") == ["a b"]
    assert split_paragraphs("first line\nsame paragraph\n\nsecond paragraph") == [
        "first line same paragraph",
        "second paragraph",
    ]
