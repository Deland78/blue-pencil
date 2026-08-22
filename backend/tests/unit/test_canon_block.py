"""Tests for the canon retrieval layer (Phase 3, Task 3 — canon-system plan §2/§4 C1).

There is NO vector search. The whole APPROVED canon renders into a deterministic,
byte-stable, budget-guarded prompt block (prompt-cache-friendly). The Chroma
adapter is DEFERRED — these tests use Mongo (mongomock) only, no fake vector
client, no chromadb.

Retrieval contract:
- ``render_canon_block`` — whole-canon (or entity-scoped) prompt block.
- ``facts_for_entities`` — deterministic Mongo query, entity-scoped.
- ``retrieve_facts`` — under budget returns all approved (callers never learn
  there is no search); the ``query`` arg is accepted and currently unused.

Unit-only: the global ``db`` is pointed at an in-memory mongomock database.
"""

import logging
import random
import re
from datetime import datetime, timezone

import mongomock
import pytest
from bson import ObjectId

from app.core.database import db
from app.models.canon import CanonFact, EntityType, Importance


@pytest.fixture()
def canon_db():
    """Point the global db at a fresh mongomock database (see test_canon_service.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("canon_block_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


PID = "proj-block-1"

# The id prefix is the parse contract (§5): one regex extracts fact ids.
FACT_ID_RE = re.compile(r"^\[fact:([0-9a-f]+)\] ")


def _approve(cs, project_id, entity_type, text, *, entity_name=None,
             importance=Importance.NORMAL, effective_from=None):
    """propose -> approve helper; returns the approved doc."""
    proposed = cs.propose_fact(
        project_id, entity_type, text,
        entity_name=entity_name, importance=importance,
        effective_from=effective_from,
    )
    return cs.approve_fact(proposed["id"])


def _scene_filter_present(filt):
    """True if ``filt`` constrains effective_from (scene ceiling in the query)."""
    if not isinstance(filt, dict):
        return False
    if "effective_from" in filt:
        return True
    return any(
        isinstance(clause, dict) and "effective_from" in clause
        for clause in filt.get("$or", [])
    )


# --- whole canon under budget ------------------------------------------------


def test_render_canon_block_includes_all_approved_facts_under_budget(canon_db):
    from app.services import canon_service as cs

    a = _approve(cs, PID, EntityType.CHARACTER, "She is a detective.",
                 entity_name="Mina Park")
    b = _approve(cs, PID, EntityType.CHARACTER, "She drinks black coffee.",
                 entity_name="Mina Park")
    c = _approve(cs, PID, EntityType.WORLD_RULE, "Magic demands a blood price.")

    block = cs.render_canon_block(PID)

    for fact in (a, b, c):
        assert fact["id"] in block
        assert fact["text"] in block
    # under budget -> no truncation marker
    assert "canon truncated" not in block


def test_render_canon_block_empty_canon_returns_empty_string(canon_db):
    """No approved facts -> "" (lets callers omit the canon section entirely,
    §5 prompt omission)."""
    from app.services import canon_service as cs

    assert cs.render_canon_block(PID) == ""


# --- only approved renders ---------------------------------------------------


def test_canon_block_excludes_proposed_rejected_retired(canon_db):
    from app.services import canon_service as cs

    approved = _approve(cs, PID, EntityType.CHARACTER, "She is left-handed.",
                        entity_name="Mina Park")

    proposed = cs.propose_fact(PID, EntityType.CHARACTER, "She fears the sea.",
                               entity_name="Mina Park")

    rejected = cs.propose_fact(PID, EntityType.CHARACTER, "She hates cats.",
                               entity_name="Mina Park")
    cs.reject_fact(rejected["id"])

    retired = _approve(cs, PID, EntityType.CHARACTER, "Her hair is black.",
                       entity_name="Mina Park")
    cs.retire_fact(retired["id"])

    block = cs.render_canon_block(PID)

    assert approved["id"] in block
    for hidden in (proposed, rejected, retired):
        assert hidden["id"] not in block
        assert hidden["text"] not in block


# --- scene ceiling is a Mongo query -----------------------------------------


def test_canon_block_scene_ceiling_filters_via_mongo(canon_db, monkeypatch):
    from app.services import canon_service as cs

    future = _approve(cs, PID, EntityType.TIMELINE_EVENT,
                      "The lighthouse burns down.", effective_from=5)
    past = _approve(cs, PID, EntityType.TIMELINE_EVENT,
                    "The lighthouse is built.", effective_from=2)
    always = _approve(cs, PID, EntityType.WORLD_RULE,
                      "The sea is cold year round.", effective_from=None)

    # Spy on the collection to prove the scene filter went into find(), not a
    # Python post-filter.
    calls = []
    real = canon_db[cs.COLLECTION]

    class _SpyColl:
        def find(self, filt=None, *a, **k):
            calls.append(filt)
            return real.find(filt, *a, **k)

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr(cs, "_coll", lambda: _SpyColl())

    block = cs.render_canon_block(PID, scene_ceiling=3)

    # the ceiling is built into the Mongo query
    assert calls, "expected find() to be called"
    assert any(_scene_filter_present(f) for f in calls)

    # effective_from=5 excluded; effective_from=2 and None included
    assert future["id"] not in block
    assert past["id"] in block
    assert always["id"] in block


# --- byte-stable ordering ----------------------------------------------------


def test_canon_block_ordering_is_byte_stable_across_calls(canon_db):
    """The block must not depend on Mongo's return order. list.sort is stable,
    so two back-to-back renders over an untouched collection can't catch a
    missing tie-break — instead we physically reorder the collection between
    renders (delete all + reinsert shuffled with a fixed seed) and require an
    IDENTICAL string. Fails if any sort key (notably the id tie-break) is
    dropped."""
    from app.services import canon_service as cs

    # Adversarial: identical importance, mixed None/set slugs, identical
    # created_at -> only the total tie-break (id) keeps ordering deterministic.
    _approve(cs, PID, EntityType.WORLD_RULE, "Alpha world rule.")
    _approve(cs, PID, EntityType.CHARACTER, "Beta.", entity_name="Mina Park")
    _approve(cs, PID, EntityType.LOCATION, "Gamma.", entity_name="Port Haven")
    _approve(cs, PID, EntityType.WORLD_RULE, "Delta rule.")
    _approve(cs, PID, EntityType.CHARACTER, "Epsilon.", entity_name="Ada Nyx")
    _approve(cs, PID, EntityType.WORLD_RULE, "Zeta rule.")
    _approve(cs, PID, EntityType.CHARACTER, "Eta.", entity_name="Mina Park")

    fixed = datetime(2020, 1, 1, tzinfo=timezone.utc)
    canon_db[cs.COLLECTION].update_many({}, {"$set": {"created_at": fixed}})

    first = cs.render_canon_block(PID)

    # Physically reorder the collection so insertion order changes.
    docs = list(canon_db[cs.COLLECTION].find({}))
    canon_db[cs.COLLECTION].delete_many({})
    for doc in docs:
        doc.pop("_id", None)
    random.Random(1337).shuffle(docs)
    canon_db[cs.COLLECTION].insert_many(docs)

    second = cs.render_canon_block(PID)

    assert first == second
    assert first  # non-empty


# --- id prefix parse contract ------------------------------------------------


def test_canon_block_lines_carry_fact_ids(canon_db):
    from app.services import canon_service as cs

    expected = {
        _approve(cs, PID, EntityType.CHARACTER, "She is a detective.",
                 entity_name="Mina Park")["id"],
        _approve(cs, PID, EntityType.WORLD_RULE, "Magic demands a blood price.")["id"],
        _approve(cs, PID, EntityType.LOCATION, "A foggy harbor town.",
                 entity_name="Port Haven")["id"],
    }

    block = cs.render_canon_block(PID)
    lines = [ln for ln in block.split("\n") if ln]

    extracted = set()
    for line in lines:
        m = FACT_ID_RE.match(line)
        assert m, f"line does not carry a fact id: {line!r}"
        extracted.add(m.group(1))

    assert extracted == expected


# --- budget guard: drop minor first, never critical --------------------------


def test_canon_block_over_budget_truncates_minor_first_never_critical(
        canon_db, monkeypatch, caplog):
    from app.services import canon_service as cs

    oid = ObjectId()
    project_id = str(oid)
    canon_db.projects.insert_one({"_id": oid, "title": "Overflow project"})

    crit = [
        _approve(cs, project_id, EntityType.WORLD_RULE, "C" * 20,
                 importance=Importance.CRITICAL)["id"]
        for _ in range(2)
    ]
    norm = [
        _approve(cs, project_id, EntityType.WORLD_RULE, "N" * 20,
                 importance=Importance.NORMAL)["id"]
        for _ in range(2)
    ]
    minor = [
        _approve(cs, project_id, EntityType.WORLD_RULE, "M" * 5000,
                 importance=Importance.MINOR)["id"]
        for _ in range(3)
    ]

    # Budget fits critical+normal (short) but not the huge minor facts.
    monkeypatch.setattr(cs.settings, "CANON_PROMPT_BUDGET_TOKENS", 200)

    with caplog.at_level(logging.WARNING, logger="app.services.canon_service"):
        block = cs.render_canon_block(project_id)

    # critical NEVER dropped
    for fid in crit:
        assert fid in block
    # normal survives here (minor dropped first)
    for fid in norm:
        assert fid in block
    # minor dropped
    for fid in minor:
        assert fid not in block

    # honest truncation marker rendered
    assert "canon truncated" in block
    assert "3 minor" in block

    # project doc flagged
    refreshed = canon_db.projects.find_one({"_id": oid})
    assert refreshed["canon_overflow"] is True

    # warning logged
    assert any(rec.levelno == logging.WARNING and "canon" in rec.message.lower()
               for rec in caplog.records)


def test_truncated_block_fits_within_char_budget(canon_db, monkeypatch):
    """When dropping minor/normal facts suffices, the truncated block (marker
    included) must actually fit the 4-chars-per-token char budget."""
    from app.services import canon_service as cs

    for _ in range(2):
        _approve(cs, PID, EntityType.WORLD_RULE, "C" * 20,
                 importance=Importance.CRITICAL)
    for _ in range(4):
        _approve(cs, PID, EntityType.WORLD_RULE, "M" * 3000,
                 importance=Importance.MINOR)

    monkeypatch.setattr(cs.settings, "CANON_PROMPT_BUDGET_TOKENS", 100)

    block = cs.render_canon_block(PID)

    assert "canon truncated" in block
    assert len(block) <= 4 * cs.settings.CANON_PROMPT_BUDGET_TOKENS


# --- retrieve_facts: under budget returns all approved -----------------------


def test_retrieve_facts_under_budget_returns_all_approved(canon_db):
    from app.services import canon_service as cs

    approved_ids = {
        _approve(cs, PID, EntityType.CHARACTER, "She is a detective.",
                 entity_name="Mina Park")["id"],
        _approve(cs, PID, EntityType.CHARACTER, "She drinks black coffee.",
                 entity_name="Mina Park")["id"],
        _approve(cs, PID, EntityType.WORLD_RULE, "Magic demands a blood price.")["id"],
    }
    # noise that must never surface
    cs.propose_fact(PID, EntityType.CHARACTER, "She fears the sea.",
                    entity_name="Mina Park")
    rejected = cs.propose_fact(PID, EntityType.CHARACTER, "She hates cats.",
                               entity_name="Mina Park")
    cs.reject_fact(rejected["id"])

    # the query arg is accepted (and currently unused) — callers cannot tell
    # there is no search.
    facts = cs.retrieve_facts(PID, "everything known about Mina Park")

    assert all(isinstance(f, CanonFact) for f in facts)
    assert {f.id for f in facts} == approved_ids


# --- entity-scoped block -----------------------------------------------------


def test_entity_scoped_block_returns_only_named_entities(canon_db):
    from app.services import canon_service as cs

    mina = _approve(cs, PID, EntityType.CHARACTER, "She is a detective.",
                    entity_name="Mina Park")
    port = _approve(cs, PID, EntityType.LOCATION, "A foggy harbor town.",
                    entity_name="Port Haven")
    rule = _approve(cs, PID, EntityType.WORLD_RULE, "Magic demands a blood price.")

    block = cs.render_canon_block(PID, entity_slugs={"mina-park"})

    assert mina["id"] in block
    assert port["id"] not in block
    assert rule["id"] not in block

    # facts_for_entities is the same deterministic Mongo scope, as models
    facts = cs.facts_for_entities(PID, {"mina-park"})
    assert {f.id for f in facts} == {mina["id"]}


# --- extract_fact_ids (GW3 Phase 2 Group M — one parser for the render format) -


def test_extract_fact_ids_parses_render_format():
    from app.services import canon_service

    block = (
        "[fact:abc123] (character: Mara) she pilots the skiff.\n"
        "[fact:def456] (rule, normal) the tower leans east.\n"
        "a stray line with no marker"
    )
    assert canon_service.extract_fact_ids(block) == {"abc123", "def456"}


def test_extract_fact_ids_round_trips_render_line():
    """Whatever _render_line emits, extract_fact_ids recovers the id — even an id
    containing a colon (the full bracket body is captured, not a colon-split)."""
    from app.services import canon_service

    line_named = canon_service._render_line(
        {"id": "id:with:colons", "entity_type": "character",
         "entity_name": "X", "text": "t"}
    )
    line_plain = canon_service._render_line(
        {"id": "plain99", "entity_type": "rule", "text": "t"}
    )
    ids = canon_service.extract_fact_ids(line_named + "\n" + line_plain)
    assert ids == {"id:with:colons", "plain99"}


def test_extract_fact_ids_empty():
    from app.services import canon_service

    assert canon_service.extract_fact_ids("") == set()
    assert canon_service.extract_fact_ids("no markers here") == set()
