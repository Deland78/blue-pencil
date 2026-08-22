"""backend/tests/unit/test_concept_versions.py — Component A (spec §3.1/§3.3).

Uses the same mongomock fixture style as test_document_service.py (docs_db).
"""
import mongomock
import pytest

from app.core.database import db
from app.models.story import ConceptDoc


@pytest.fixture()
def docs_db():
    """Point the global db at a fresh mongomock database (see test_document_service.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("concept_versions_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def test_concept_doc_has_version_count():
    assert ConceptDoc(project_id="p").version_count == 0


def test_snapshot_kind_concept_versions_the_concept_doc(docs_db):
    from app.services import concept_service as cs, document_service as ds
    concept = cs.get_or_create_concept("p")
    cs.save_concept_blocks("p", [{"text": "the concept"}],
                           expected_updated_at=concept["updated_at"])

    version = ds.snapshot("p", "first cut", doc_kind="concept")

    assert version["number"] == 1
    assert version["document_id"] == cs.get_concept("p")["_id"]   # concept stream, not manuscript
    assert [b["text"] for b in version["blocks"]] == ["the concept"]
    assert cs.get_concept("p")["version_count"] == 1              # display cache updated


def test_get_or_create_dispatcher_rejects_unknown_kind(docs_db):
    from app.services import document_service as ds
    with pytest.raises(ValueError):
        ds._get_or_create("p", "beats")


# --- Task 2: concept version round-trip (spec §3.3/§9) -----------------------

def _saved_concept(cs, project_id, texts):
    doc = cs.get_or_create_concept(project_id)
    return cs.save_concept_blocks(
        project_id, [{"text": t} for t in texts],
        expected_updated_at=doc["updated_at"])


def test_concept_round_trip_snapshot_list_get_diff_restore(docs_db):
    from app.services import concept_service as cs, document_service as ds
    _saved_concept(cs, "p", ["alpha"])
    ds.snapshot("p", "one", doc_kind="concept")                        # v1
    doc = cs.get_concept("p")
    cs.save_concept_blocks("p", [{"text": "beta"}],
                           expected_updated_at=doc["updated_at"])
    ds.snapshot("p", "two", doc_kind="concept")                        # v2

    versions = ds.list_versions("p", doc_kind="concept")
    assert [v["number"] for v in versions] == [2, 1]                   # newest first
    assert "blocks" not in versions[0]                                 # summary projection

    v1 = ds.get_version("p", 1, doc_kind="concept")
    assert [b["text"] for b in v1["blocks"]] == ["alpha"]

    ops = ds.diff_versions("p", 1, 2, doc_kind="concept")
    assert {"op": "del", "text": "alpha", "origin": "writer"} in ops
    assert {"op": "add", "text": "beta", "origin": "writer"} in ops

    restored = ds.restore("p", 1, doc_kind="concept")
    assert [b["text"] for b in restored["blocks"]] == ["alpha"]
    names = [v["name"] for v in ds.list_versions("p", doc_kind="concept")]
    assert any("restored from v1" in n for n in names)                 # history only grows


def test_version_streams_are_independent_per_doc(docs_db):
    from app.services import concept_service as cs, document_service as ds
    ds.save_blocks("p", [{"text": "manuscript text"}])
    ds.snapshot("p", None)                                             # manuscript v1
    ds.snapshot("p", None)                                             # manuscript v2
    _saved_concept(cs, "p", ["concept text"])
    cv = ds.snapshot("p", None, doc_kind="concept")

    assert cv["number"] == 1                                           # own stream, no collision
    assert len(ds.list_versions("p")) == 2                             # manuscript untouched
    assert len(ds.list_versions("p", doc_kind="concept")) == 1
    # prune scoping: pools are per document_id already — a concept prune
    # never sees manuscript rows (unique (document_id, number) backstop).


def test_concept_restore_preserves_beats_and_sessions(docs_db):
    from app.services import concept_service as cs, document_service as ds
    _saved_concept(cs, "p", ["original"])
    beat = cs.add_beat("p", "opening", "the hook")
    cs.add_source_session("p", "sess-1")
    ds.snapshot("p", "keep", doc_kind="concept")                       # v1
    doc = cs.get_concept("p")
    cs.save_concept_blocks("p", [{"text": "rewritten"}],
                           expected_updated_at=doc["updated_at"])

    ds.restore("p", 1, doc_kind="concept")

    after = cs.get_concept("p")
    assert [b["text"] for b in after["blocks"]] == ["original"]        # text reverted
    assert [b["id"] for b in after["beats"]] == [beat["id"]]           # beats NOT versioned (§3.3)
    assert after["source_session_ids"] == ["sess-1"]


def test_concept_restore_cas_409_on_moved_stamp(docs_db, monkeypatch):
    """Mirror of test_document_service's restore race: a concept save landing
    between restore's read and its $set moves updated_at → StaleFixError,
    nothing written, no orphaned restore row (§3.3 CAS transfer)."""
    from app.services import concept_service as cs, document_service as ds
    _saved_concept(cs, "p", ["original"])
    ds.snapshot("p", "v1", doc_kind="concept")
    doc = cs.get_concept("p")
    cs.save_concept_blocks("p", [{"text": "edited"}],
                           expected_updated_at=doc["updated_at"])

    real = ds._snapshot_if_differs

    def racing(project_id, name, *args, **kwargs):
        result = real(project_id, name, *args, **kwargs)
        latest = cs.get_concept("p")
        cs.save_concept_blocks("p", [{"text": "concurrent writer save"}],
                               expected_updated_at=latest["updated_at"])
        return result

    monkeypatch.setattr(ds, "_snapshot_if_differs", racing)
    with pytest.raises(ds.StaleFixError):
        ds.restore("p", 1, doc_kind="concept")

    stored = cs.get_concept("p")
    assert stored["blocks"][0]["text"] == "concurrent writer save"     # race winner survives
    assert not any("restored from" in v["name"]
                   for v in ds.list_versions("p", doc_kind="concept"))


# --- Task 3: concept rolling auto-snapshot (spec §3.2) -----------------------

def test_concept_deletion_guard_snapshots_pre_save_state(docs_db):
    from app.services import concept_service as cs, document_service as ds
    words = " ".join(f"w{i}" for i in range(100))
    _saved_concept(cs, "p", [words])                       # 100 words stored
    doc = cs.get_concept("p")

    cs.save_concept_blocks("p", [{"text": "tiny now"}],    # drops 98 ≥ max(50, 10)
                           expected_updated_at=doc["updated_at"])

    autos = [v for v in ds.list_versions("p", doc_kind="concept") if v["kind"] == "auto"]
    assert len(autos) >= 1
    v = ds.get_version("p", autos[0]["number"], doc_kind="concept")
    assert v["auto_reason"] == "deletion_guard"
    assert v["blocks"][0]["text"] == words                 # PRE-save state captured


def test_concept_full_wipe_snapshots_even_below_threshold(docs_db):
    from app.services import concept_service as cs, document_service as ds
    _saved_concept(cs, "p", ["only four small words"])     # < 50 words
    doc = cs.get_concept("p")
    cs.save_concept_blocks("p", [], expected_updated_at=doc["updated_at"])
    autos = [v for v in ds.list_versions("p", doc_kind="concept") if v["kind"] == "auto"]
    assert autos and ds.get_version("p", autos[0]["number"],
                                    doc_kind="concept")["auto_reason"] == "deletion_guard"


def test_concept_cadence_bootstrap_versions_never_versioned_doc(docs_db):
    """§3.2: a non-empty never-versioned concept gets its v1 checkpoint on the
    first post-deploy save — the pre-save state, no migration script."""
    from app.services import concept_service as cs, document_service as ds
    _saved_concept(cs, "p", ["pre-existing concept text"])   # save 1: doc was empty → no bootstrap
    assert ds.list_versions("p", doc_kind="concept") == []
    doc = cs.get_concept("p")
    cs.save_concept_blocks("p", [{"text": "pre-existing concept text, edited"}],
                           expected_updated_at=doc["updated_at"])  # save 2: non-empty + unversioned
    versions = ds.list_versions("p", doc_kind="concept")
    assert len(versions) == 1
    v = ds.get_version("p", 1, doc_kind="concept")
    assert v["kind"] == "auto" and v["auto_reason"] == "cadence"
    assert v["blocks"][0]["text"] == "pre-existing concept text"


def test_concept_insurance_survives_refused_save_and_never_prunes(docs_db, monkeypatch):
    """§3.2 ordering pin: snapshot BEFORE the CAS write; prune only AFTER a
    landed write. A stale (refused) save keeps its insurance row, prunes nothing."""
    from app.services import concept_service as cs, document_service as ds
    words = " ".join(f"w{i}" for i in range(100))
    first = _saved_concept(cs, "p", [words])
    stale_token = first["updated_at"]
    cs.save_concept_blocks("p", [{"text": words + " more"}],
                           expected_updated_at=first["updated_at"])   # moves the stamp

    calls = []
    monkeypatch.setattr(ds, "_prune_auto_snapshots", lambda *a, **k: calls.append(a) or 0)
    with pytest.raises(cs.StaleSaveError):
        cs.save_concept_blocks("p", [{"text": "tiny"}],               # would trigger guard
                               expected_updated_at=stale_token)
    assert calls == []                                                # no prune on refusal
    autos = [v for v in ds.list_versions("p", doc_kind="concept") if v["kind"] == "auto"]
    # The DELETION-GUARD insurance row specifically (1a review fix): the earlier
    # landed save leaves a cadence-bootstrap auto row, so a bare `assert autos`
    # would pass even if the guard snapshot regressed to after-the-CAS-check.
    guard_rows = [v for v in autos if v.get("auto_reason") == "deletion_guard"]
    assert guard_rows, f"no deletion_guard insurance row; autos={autos}"
    captured = ds.get_version("p", guard_rows[0]["number"], doc_kind="concept")
    assert "w0" in captured["blocks"][0]["text"]          # PRE-refusal state captured


def test_concept_guard_uses_true_block_count_not_stale_cache(docs_db):
    """1a review fix: the deletion guard computes the stored word count from
    BLOCKS, never the cached word_count display field — a stale (understated)
    cache must not make the guard under-fire on the U2 disaster path."""
    from app.core.database import db
    from app.services import concept_service as cs, document_service as ds
    words = " ".join(f"w{i}" for i in range(100))
    _saved_concept(cs, "p", [words])
    # Simulate a lost cache refresh (e.g. an AI append's second write failing):
    # blocks hold 100 words but the display cache claims 3.
    db.db["documents"].update_one(
        {"project_id": "p", "kind": "concept"}, {"$set": {"word_count": 3}})
    doc = cs.get_concept("p")

    cs.save_concept_blocks("p", [{"text": "tiny now"}],
                           expected_updated_at=doc["updated_at"])

    autos = [v for v in ds.list_versions("p", doc_kind="concept")
             if v.get("auto_reason") == "deletion_guard"]
    assert autos, "guard under-fired on a stale word_count cache"
    v = ds.get_version("p", autos[0]["number"], doc_kind="concept")
    assert v["word_count"] == 100                          # true count recorded


def test_legacy_doc_without_word_count_field_survives_guard_path(docs_db):
    """1a review fix: a legacy doc missing the cached word_count field must not
    KeyError inside snapshot/_snapshot_if_differs when the guard fires — the
    exact save the guard exists to protect must never 500 on it."""
    from app.core.database import db
    from app.services import concept_service as cs, document_service as ds
    words = " ".join(f"w{i}" for i in range(100))
    _saved_concept(cs, "p", [words])
    db.db["documents"].update_one(
        {"project_id": "p", "kind": "concept"}, {"$unset": {"word_count": ""}})
    doc = cs.get_concept("p")

    cs.save_concept_blocks("p", [{"text": "tiny now"}],    # guard fires; must not raise
                           expected_updated_at=doc["updated_at"])

    autos = [v for v in ds.list_versions("p", doc_kind="concept")
             if v.get("auto_reason") == "deletion_guard"]
    assert autos and ds.get_version(
        "p", autos[0]["number"], doc_kind="concept")["word_count"] == 100
