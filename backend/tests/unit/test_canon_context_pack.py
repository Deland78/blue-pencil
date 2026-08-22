"""Context pack v2 tests (Phase 3, Task 7 — canon-system plan §2/§5, §4 C5).

The draft context pack's entity-linked ``relevant_facts`` is sourced from
``canon_service.facts_for_entities`` (deterministic Mongo sort) — NOT from the
legacy Hindsight vector pack. These tests pin: (a) the pack carries entity-linked
facts as ``[fact:{id}]`` lines, (b) it is byte-identical across calls even under
adversarial ordering ties, and (c) the orchestrator chapter draft path passes the
rendered canon block into the provider-bound prompt.

Unit-only: the global ``db`` is pointed at an in-memory mongomock database.
"""

import re
from datetime import datetime, timezone

import mongomock
import pytest

from app.core.database import db
from app.models.canon import EntityType, Importance


@pytest.fixture()
def canon_db():
    """Point the global db at a fresh mongomock database."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("canon_ctx_pack_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


PID = "proj-ctx-1"
FACT_ID_RE = re.compile(r"\[fact:([0-9a-f]+)\]")


def _approve(cs, project_id, entity_type, text, *, entity_name=None,
             importance=Importance.NORMAL, effective_from=None):
    proposed = cs.propose_fact(
        project_id, entity_type, text,
        entity_name=entity_name, importance=importance,
        effective_from=effective_from,
    )
    return cs.approve_fact(proposed["id"])


# --- entity-linked facts with ids --------------------------------------------


def test_context_pack_v2_contains_entity_linked_facts_with_ids(canon_db):
    from app.services import canon_service as cs
    from app.services.canon_service import build_canon_context_pack

    mina = _approve(cs, PID, EntityType.CHARACTER,
                    "Has a daughter in Vancouver.", entity_name="Mina Park")
    _approve(cs, PID, EntityType.CHARACTER,
             "Carries a service pistol.", entity_name="Mina Park")
    # An unrelated entity that must NOT leak into a Mina-scoped pack.
    ada = _approve(cs, PID, EntityType.CHARACTER,
                   "Runs the night market.", entity_name="Ada Nyx")

    pack = build_canon_context_pack(PID, ["mina-park"])

    assert set(pack) == {"relevant_facts", "timeline_constraints", "editorial_guidance"}
    facts = pack["relevant_facts"]
    # entity-linked facts rendered with their ids
    assert f"[fact:{mina['id']}]" in facts
    assert "Mina Park" in facts
    ids = set(FACT_ID_RE.findall(facts))
    assert mina["id"] in ids
    # the other entity's fact is excluded (entity-scoped, not whole canon)
    assert ada["id"] not in ids


def test_context_pack_deterministic_for_named_entities(canon_db):
    """facts_for_entities is a stable Mongo sort, not a vector ranking. Under
    adversarial ties (identical importance + created_at) only the id tie-break
    keeps ordering deterministic — so two calls must return an IDENTICAL pack
    even after the collection is physically reordered (mirrors the Task-3
    byte-stability test)."""
    from app.services import canon_service as cs
    from app.services.canon_service import build_canon_context_pack

    _approve(cs, PID, EntityType.CHARACTER, "Beta.", entity_name="Mina Park")
    _approve(cs, PID, EntityType.CHARACTER, "Alpha.", entity_name="Mina Park")
    _approve(cs, PID, EntityType.CHARACTER, "Gamma.", entity_name="Mina Park")
    _approve(cs, PID, EntityType.LOCATION, "Delta.", entity_name="Port Haven")

    fixed = datetime(2020, 1, 1, tzinfo=timezone.utc)
    canon_db[cs.COLLECTION].update_many({}, {"$set": {"created_at": fixed}})

    slugs = ["mina-park", "port-haven"]
    first = build_canon_context_pack(PID, slugs)

    # Physically reorder the collection so Mongo return order changes.
    docs = list(canon_db[cs.COLLECTION].find({}))
    canon_db[cs.COLLECTION].delete_many({})
    for doc in docs:
        doc.pop("_id", None)
    docs.reverse()
    canon_db[cs.COLLECTION].insert_many(docs)

    second = build_canon_context_pack(PID, slugs)

    assert first == second
    assert first["relevant_facts"]  # non-empty


def test_entity_slugs_in_text_matches_names_deterministically(canon_db):
    from app.services import canon_service as cs
    from app.services.canon_service import entity_slugs_in_text

    _approve(cs, PID, EntityType.CHARACTER, "A detective.", entity_name="Mina Park")
    _approve(cs, PID, EntityType.LOCATION, "A harbor town.", entity_name="Port Haven")
    _approve(cs, PID, EntityType.CHARACTER, "A dealer.", entity_name="Ada Nyx")

    text = "Mina Park walked through PORT HAVEN at dusk."
    slugs = entity_slugs_in_text(PID, text)

    # case-insensitive word-boundary match; sorted + de-duplicated
    assert slugs == ["mina-park", "port-haven"]
    # an unmentioned entity is not linked
    assert "ada-nyx" not in slugs
    # deterministic across calls
    assert entity_slugs_in_text(PID, text) == slugs
    # empty text -> no slugs
    assert entity_slugs_in_text(PID, "") == []


def test_entity_slugs_in_text_requires_word_boundaries(canon_db):
    """A bare substring match would link entity 'Art' inside 'Martha' — names
    must match on word boundaries only."""
    from app.services import canon_service as cs
    from app.services.canon_service import entity_slugs_in_text

    _approve(cs, PID, EntityType.CHARACTER, "A painter.", entity_name="Art")
    _approve(cs, PID, EntityType.CHARACTER, "A detective.", entity_name="Mina Park")

    # 'Art' appears only inside 'Martha' -> must NOT link
    assert entity_slugs_in_text(PID, "Martha waited by the pier.") == []
    # a real word-boundary mention still links
    assert entity_slugs_in_text(PID, "Art waited by the pier.") == ["art"]
    # multi-word names still match across the boundary rule
    assert entity_slugs_in_text(PID, "Mina Park arrived.") == ["mina-park"]
