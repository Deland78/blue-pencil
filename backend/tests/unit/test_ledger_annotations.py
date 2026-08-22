"""Tests for ledger row annotations (GW3 Phase 5, Task 1, Binding 1).

Partial label/category/feedback update on a ledger row with validation
(label ∈ good|bad|None, category ∈ stored set or blank, feedback ≤ 500 chars).
"""

import mongomock
import pytest

from app.core.database import db
from app.services import ledger_annotations_service as las
from app.services import ledger_categories_service as lcs


@pytest.fixture()
def anno_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("anno_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def _seed_row(anno_db, entry_id="e1"):
    anno_db.ledger_entries.insert_one({
        "_id": entry_id, "workflow": "table.editor", "provider": "sdk",
        "model": "claude-opus-4-8", "prompt": "p", "output": "o",
        "is_error": False, "outcome": None,
        "label": None, "category": None,
        "prompt_feedback": None, "output_feedback": None,
    })
    return entry_id


def test_sets_label_category_and_feedback(anno_db):
    lcs.get_categories()  # seed the set so "voice" validates
    eid = _seed_row(anno_db)
    row = las.set_annotation(eid, label="bad", category="voice",
                             output_feedback="too purple")
    assert row["label"] == "bad"
    assert row["category"] == "voice"
    assert row["output_feedback"] == "too purple"
    assert row["id"] == eid and "_id" not in row


def test_partial_update_leaves_other_fields_untouched(anno_db):
    lcs.get_categories()
    eid = _seed_row(anno_db)
    las.set_annotation(eid, label="good")
    las.set_annotation(eid, output_feedback="nice")
    stored = anno_db.ledger_entries.find_one({"_id": eid})
    assert stored["label"] == "good"          # not clobbered by the 2nd call
    assert stored["output_feedback"] == "nice"


def test_label_can_be_cleared_to_none(anno_db):
    eid = _seed_row(anno_db)
    las.set_annotation(eid, label="good")
    las.set_annotation(eid, label=None)
    assert anno_db.ledger_entries.find_one({"_id": eid})["label"] is None


def test_bad_label_raises(anno_db):
    eid = _seed_row(anno_db)
    with pytest.raises(ValueError):
        las.set_annotation(eid, label="maybe")


def test_unknown_category_raises(anno_db):
    lcs.get_categories()
    eid = _seed_row(anno_db)
    with pytest.raises(ValueError):
        las.set_annotation(eid, category="not_a_real_category")


def test_category_can_be_blanked(anno_db):
    lcs.get_categories()
    eid = _seed_row(anno_db)
    las.set_annotation(eid, category="voice")
    las.set_annotation(eid, category=None)
    assert anno_db.ledger_entries.find_one({"_id": eid})["category"] is None


def test_oversize_feedback_raises(anno_db):
    eid = _seed_row(anno_db)
    with pytest.raises(ValueError):
        las.set_annotation(eid, output_feedback="x" * 501)
    with pytest.raises(ValueError):
        las.set_annotation(eid, prompt_feedback="y" * 501)


def test_feedback_at_the_cap_is_allowed(anno_db):
    eid = _seed_row(anno_db)
    row = las.set_annotation(eid, output_feedback="z" * 500)
    assert len(row["output_feedback"]) == 500


def test_missing_id_is_a_noop(anno_db):
    # a valid-but-unknown id writes nothing and returns None (no crash)
    assert las.set_annotation("nope", label="good") is None


def test_validation_runs_before_the_db(anno_db):
    # a bad value raises even when the id is unknown (validation is not gated on
    # the row existing)
    with pytest.raises(ValueError):
        las.set_annotation("nope", label="bogus")
