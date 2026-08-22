"""Tests for the Trace-Ledger category set (GW3 Phase 5, Task 1, Binding 1).

A NEW stored taxonomy, separate from calibration EvalDimension: seeded with the
five spec categories on first read, extended by the writer with case/whitespace-
insensitive dedup.
"""

import mongomock
import pytest

from app.core.database import db
from app.services import ledger_categories_service as lcs


@pytest.fixture()
def cat_db():
    """Point the global db at a fresh mongomock database."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("cat_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def test_first_read_seeds_the_five_spec_categories(cat_db):
    cats = lcs.get_categories()
    assert cats == [
        "voice", "structure_tension", "character",
        "continuity_canon", "instruction_following",
    ]
    # and it persisted the set (not just returned the seed)
    doc = cat_db[lcs.COLLECTION].find_one({"_id": lcs._DOC_ID})
    assert doc is not None
    assert len(doc["categories"]) == 5


def test_second_read_does_not_reseed_or_duplicate(cat_db):
    lcs.get_categories()
    cats = lcs.get_categories()
    assert len(cats) == 5  # idempotent seed


def test_add_category_appends_and_returns_full_set(cat_db):
    lcs.get_categories()
    out = lcs.add_category("pacing")
    assert "pacing" in out
    assert len(out) == 6


def test_add_existing_category_is_a_noop_case_insensitive(cat_db):
    lcs.get_categories()
    before = lcs.get_categories()
    out = lcs.add_category("Voice")           # already present as "voice"
    assert out.count("voice") == 1
    assert set(out) == set(before)            # no growth


def test_add_normalizes_whitespace_to_a_slug(cat_db):
    lcs.get_categories()
    out = lcs.add_category("  Plot   Twist ")
    assert "plot_twist" in out
    # "structure tension" (space) collides with the seeded "structure_tension"
    before = set(lcs.get_categories())
    out2 = lcs.add_category("structure tension")
    assert set(out2) == before                # deduped onto the seed


def test_blank_add_is_a_noop(cat_db):
    lcs.get_categories()
    out = lcs.add_category("   ")
    assert len(out) == 5


def test_no_db_degrades_to_seed_list(cat_db):
    original_db = db.db
    db.db = None
    try:
        assert lcs.get_categories() == list(lcs.SEED_CATEGORIES)
        assert lcs.add_category("x") == list(lcs.SEED_CATEGORIES)
    finally:
        db.db = original_db
