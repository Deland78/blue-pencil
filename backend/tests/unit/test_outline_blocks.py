"""Tests for the GW 3.8 outline (BlockNote free-form outliner).

The outline is stored as opaque BlockNote document JSON in a NEW ``outline_blocks``
field on the concept document — independent of the legacy ``beats`` array (fresh
start, no migration). Persistence is whole-document, last-write-wins, write-disjoint
from the concept prose ``blocks``/CAS ``updated_at`` token (so an outline save can
never 409 the concept editor). No AI, no ledger, no version history.
"""

import mongomock
import pytest

from app.core.database import db
from app.models.story import ConceptDoc


# --- model -------------------------------------------------------------------

def test_concept_doc_defaults_outline_blocks_to_empty_list():
    doc = ConceptDoc(project_id="p1")
    assert doc.outline_blocks == []


def test_concept_doc_round_trips_opaque_outline_blocks():
    blocks = [{"id": "a1", "type": "outlineItem", "props": {"status": "new"},
               "content": [{"type": "text", "text": "Open on the harbor"}], "children": []}]
    doc = ConceptDoc(project_id="p1", outline_blocks=blocks)
    dumped = doc.model_dump(by_alias=True, mode="json")
    assert dumped["outline_blocks"] == blocks


# --- service -----------------------------------------------------------------

@pytest.fixture()
def docs_db():
    """Point the global db at a fresh mongomock database (mirrors test_concept_service.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("outline_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def test_get_outline_empty_for_fresh_project(docs_db):
    from app.services import concept_service
    assert concept_service.get_outline("proj-new") == []


def test_save_then_get_outline_round_trips(docs_db):
    from app.services import concept_service
    blocks = [{"id": "a1", "type": "outlineItem", "props": {"status": "draft"},
               "content": [{"type": "text", "text": "Inciting incident"}], "children": []}]
    concept_service.save_outline("proj-1", blocks)
    assert concept_service.get_outline("proj-1") == blocks


def test_save_outline_does_not_touch_concept_blocks_or_updated_at(docs_db):
    from app.services import concept_service
    concept = concept_service.get_or_create_concept("proj-2")
    before = concept.get("updated_at")
    concept_service.save_outline("proj-2", [{"id": "x", "type": "outlineItem",
                                             "props": {}, "content": [], "children": []}])
    after = concept_service.get_concept("proj-2")
    assert after.get("updated_at") == before          # CAS token untouched
    assert after.get("blocks", []) == concept.get("blocks", [])


def test_save_outline_rejects_non_list(docs_db):
    from app.services import concept_service
    with pytest.raises(ValueError):
        concept_service.save_outline("proj-3", {"not": "a list"})


def test_save_outline_rejects_oversize_payload(docs_db):
    from app.services import concept_service
    huge = [{"id": "b", "type": "outlineItem", "props": {},
             "content": [{"type": "text", "text": "x" * 2_000_000}], "children": []}]
    with pytest.raises(ValueError):
        concept_service.save_outline("proj-4", huge)
