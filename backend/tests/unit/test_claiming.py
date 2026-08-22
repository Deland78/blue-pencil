"""Tests for block-granular claiming (Phase 2, Task 3, FDD §7.2).

When the writer edits the TEXT of an AI-origin block, that block is *claimed*:
its origin flips wholly to ``writer`` and its ``job_id`` clears — the writer has
made the words theirs. The claim path never changes block structure (no
splitting) and the id is kept. Unchanged AI blocks are untouched; writer blocks
never reattribute on text edits; client-sent origin stays ignored (Task-1 rule).

Sentence-granularity claiming is deferred; this is the block-level fallback.
"""

import mongomock
import pytest

from app.core.database import db


@pytest.fixture()
def docs_db():
    """Point the global db at a fresh mongomock database (see test_document_service.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("claiming_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def _seed_ai_block(docs_db, ds, *, origin="ai_draft", text="the model wrote this",
                   job_id="job-9", bid="k1"):
    manuscript = ds.get_or_create_manuscript("p")
    docs_db.documents.update_one(
        {"_id": manuscript["_id"]},
        {"$set": {"blocks": [
            {"id": bid, "type": "paragraph", "origin": origin,
             "text": text, "level": None, "job_id": job_id},
        ]}},
    )
    return manuscript


def test_edited_ai_block_flips_wholly_to_writer_id_kept(docs_db):
    from app.services import document_service as ds

    _seed_ai_block(docs_db, ds)
    doc = ds.save_blocks("p", [
        {"id": "k1", "type": "paragraph", "origin": "ai_draft",
         "text": "the model wrote this, but I edited it heavily"},
    ])

    block = doc["blocks"][0]
    assert block["id"] == "k1"                # id kept, no splitting
    assert len(doc["blocks"]) == 1
    assert block["origin"] == "writer"        # claimed
    assert block["job_id"] is None
    assert block["text"] == "the model wrote this, but I edited it heavily"


def test_unchanged_ai_block_untouched(docs_db):
    from app.services import document_service as ds

    _seed_ai_block(docs_db, ds)
    # client even lies "writer", but text is byte-identical -> no claim
    doc = ds.save_blocks("p", [
        {"id": "k1", "origin": "writer", "text": "the model wrote this"},
    ])

    block = doc["blocks"][0]
    assert block["origin"] == "ai_draft"      # stored origin preserved
    assert block["job_id"] == "job-9"


def test_client_origin_still_ignored_with_claiming_active(docs_db):
    from app.services import document_service as ds

    _seed_ai_block(docs_db, ds)
    doc = ds.save_blocks("p", [
        # unchanged AI block: client claims writer -> ignored, stays ai
        {"id": "k1", "origin": "writer", "text": "the model wrote this"},
        # brand-new id: client claims ai_edit -> forced writer
        {"id": "n2", "origin": "ai_edit", "text": "brand new writer prose"},
    ])

    by_id = {b["id"]: b for b in doc["blocks"]}
    assert by_id["k1"]["origin"] == "ai_draft"
    assert by_id["k1"]["job_id"] == "job-9"
    assert by_id["n2"]["origin"] == "writer"
    assert by_id["n2"]["job_id"] is None


def test_writer_block_edits_never_flip_or_split(docs_db):
    from app.services import document_service as ds

    manuscript = ds.get_or_create_manuscript("p")
    docs_db.documents.update_one(
        {"_id": manuscript["_id"]},
        {"$set": {"blocks": [
            {"id": "w1", "type": "paragraph", "origin": "writer",
             "text": "writer wrote this", "level": None, "job_id": None},
        ]}},
    )
    doc = ds.save_blocks("p", [
        {"id": "w1", "origin": "ai_draft", "text": "writer wrote this, now edited"},
    ])

    block = doc["blocks"][0]
    assert len(doc["blocks"]) == 1            # never split
    assert block["origin"] == "writer"        # text change never flips a writer block
    assert block["job_id"] is None


def test_claim_clears_job_id(docs_db):
    from app.services import document_service as ds

    _seed_ai_block(docs_db, ds, origin="ai_edit", job_id="job-42")
    doc = ds.save_blocks("p", [
        {"id": "k1", "text": "the model wrote this — reworked heavily"},
    ])

    assert doc["blocks"][0]["origin"] == "writer"
    assert doc["blocks"][0]["job_id"] is None


def test_save_blocks_lazily_coerces_stored_legacy_ai(docs_db):
    """Interim lazy-coercion: a stored legacy ``origin="ai"`` block that the
    writer PUTs back UNCHANGED becomes ``ai_draft`` (origin authority preserved,
    not claimed) — pins Task-1's before-validator behavior under claiming."""
    from app.services import document_service as ds

    manuscript = ds.get_or_create_manuscript("p")
    docs_db.documents.update_one(
        {"_id": manuscript["_id"]},
        {"$set": {"blocks": [
            {"id": "k1", "type": "paragraph", "origin": "ai",
             "text": "legacy ai text", "level": None, "job_id": "j0"},
        ]}},
    )
    doc = ds.save_blocks("p", [
        {"id": "k1", "origin": "writer", "text": "legacy ai text"},  # UNCHANGED
    ])

    block = doc["blocks"][0]
    assert block["origin"] == "ai_draft"      # legacy "ai" coerced, not claimed
    assert block["job_id"] == "j0"
