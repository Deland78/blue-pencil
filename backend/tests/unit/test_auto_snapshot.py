"""Tests for GW3 Phase 0 rolling auto-snapshot machinery (UAT U2 data-safety).

Covers `VersionKind.AUTO`, the kind-aware `_snapshot_if_differs` primitive, the
large-deletion snapshot-before-write guard, the rolling 10-min cadence trigger,
and auto-only retention pruning (keep last 20). The service is the single
read/write path for a project's manuscript (docs/fdd.md §2.2/§2.7/§6); these
tests exercise it against a fresh mongomock DB, same pattern as
test_document_service.py.
"""

from datetime import datetime, timedelta, timezone

import mongomock
import pytest

from app.core.database import db
from app.models.document import VersionKind


@pytest.fixture()
def docs_db():
    """Point the global db at a fresh mongomock database (see test_document_service.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("auto_snapshot_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


# --- Task 1: VersionKind.AUTO + kind-aware snapshot primitive -----------------

def test_version_kind_auto_exists():
    assert VersionKind.AUTO == "auto"
    assert VersionKind.AUTO.value == "auto"


def test_snapshot_if_differs_writes_auto_kind(docs_db):
    from app.services import document_service as ds

    # give the manuscript some content with no version yet -> snapshot fires
    ds.save_blocks("p", [{"text": "hello world"}])
    version = ds._snapshot_if_differs("p", "auto tick", kind=VersionKind.AUTO)

    assert version is not None
    assert version["kind"] == "auto"


def test_snapshot_if_differs_defaults_to_manual_kind(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "hello world"}])
    version = ds._snapshot_if_differs("p", "insurance")

    assert version is not None
    assert version["kind"] == "manual"


def test_snapshot_if_differs_returns_none_when_unchanged(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "hello world"}])
    first = ds._snapshot_if_differs("p", "first", kind=VersionKind.AUTO)
    assert first is not None
    # nothing changed since -> no second snapshot
    assert ds._snapshot_if_differs("p", "second", kind=VersionKind.AUTO) is None


# --- Task 2: large-deletion snapshot-before-write guard -----------------------

def _words(n: int) -> str:
    return " ".join(f"w{i}" for i in range(n))


def _auto_versions(ds, project_id):
    return [v for v in ds.list_versions(project_id) if v["kind"] == "auto"]


def test_large_deletion_snapshots_presave_state(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(100)}])          # stored: 100 words
    ds.save_blocks("p", [{"text": _words(5)}])            # drop 95 >= max(50, 10)

    autos = _auto_versions(ds, "p")
    assert len(autos) == 1
    v = ds.get_version("p", autos[0]["number"])
    assert v["word_count"] == 100                          # PRE-deletion state captured
    assert "before large deletion" in v["name"]


def test_small_deletion_no_snapshot(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(100)}])
    ds.snapshot("p", "baseline")                          # keep cadence quiet
    ds.save_blocks("p", [{"text": _words(95)}])           # drop 5 < max(50, 10)

    assert _auto_versions(ds, "p") == []


def test_growth_no_snapshot(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(100)}])
    ds.snapshot("p", "baseline")                          # keep cadence quiet
    ds.save_blocks("p", [{"text": _words(150)}])          # growth, no drop

    assert _auto_versions(ds, "p") == []


def test_guard_never_fires_on_empty_stored(docs_db):
    from app.services import document_service as ds

    # first-ever save on an empty manuscript: stored word count is 0, so the
    # large-deletion guard must not fire (nothing to protect yet).
    ds.save_blocks("p", [{"text": _words(500)}])

    assert _auto_versions(ds, "p") == []


# --- Task 3: rolling cadence trigger + retention pruning ----------------------

def _age_all_versions(docs_db, ds, minutes: int):
    old = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    docs_db[ds.VERSIONS].update_many({}, {"$set": {"created_at": old}})


def test_cadence_fires_when_newest_stale_and_blocks_differ(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(30)}])
    ds.snapshot("p", "baseline")                     # newest version: 30 words
    ds.save_blocks("p", [{"text": _words(50)}])      # stored now 50; version fresh
    assert _auto_versions(ds, "p") == []             # newest fresh -> no cadence yet

    _age_all_versions(docs_db, ds, minutes=11)
    ds.save_blocks("p", [{"text": _words(55)}])      # pre-save 50 differs from 30

    autos = _auto_versions(ds, "p")
    assert len(autos) == 1
    v = ds.get_version("p", autos[0]["number"])
    assert v["word_count"] == 50                     # captured pre-save state


def test_cadence_no_snapshot_when_identical_to_newest(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(30)}])
    ds.snapshot("p", "baseline")                     # 30 words
    _age_all_versions(docs_db, ds, minutes=11)
    ds.save_blocks("p", [{"text": _words(30)}])      # identical to newest, aged

    assert _auto_versions(ds, "p") == []


def _seed_version(docs_db, ds, doc_id, number, kind, auto_reason=None):
    record = {
        "_id": f"seed-{doc_id}-{number}",
        "document_id": doc_id,
        "project_id": "p",
        "number": number,
        "name": f"v{number}",
        "kind": kind,
        "blocks": [],
        "word_count": 0,
        "created_at": datetime.now(timezone.utc),
    }
    if auto_reason is not None:
        record["auto_reason"] = auto_reason
    docs_db[ds.VERSIONS].insert_one(record)


def test_prune_keeps_newest_20_auto_and_never_prunes_other_kinds(docs_db):
    from app.services import document_service as ds

    doc_id = "doc-1"
    for n in range(1, 26):                            # 25 auto versions (1..25)
        _seed_version(docs_db, ds, doc_id, n, "auto")
    _seed_version(docs_db, ds, doc_id, 26, "manual")
    _seed_version(docs_db, ds, doc_id, 27, "restore")
    _seed_version(docs_db, ds, doc_id, 28, "import")

    pruned = ds._prune_auto_snapshots(doc_id)

    assert pruned == 5
    autos = list(docs_db[ds.VERSIONS].find({"document_id": doc_id, "kind": "auto"}))
    assert len(autos) == 20
    assert sorted(v["number"] for v in autos) == list(range(6, 26))  # oldest 5 gone
    for k in ("manual", "restore", "import"):        # other kinds untouched
        assert docs_db[ds.VERSIONS].count_documents(
            {"document_id": doc_id, "kind": k}) == 1
    # pruning removes rows, never renumbers: next number still derives from max
    assert ds._next_number(doc_id) == 29


def test_prune_noop_when_under_cap(docs_db):
    from app.services import document_service as ds

    doc_id = "doc-2"
    for n in range(1, 6):
        _seed_version(docs_db, ds, doc_id, n, "auto")
    assert ds._prune_auto_snapshots(doc_id) == 0
    assert docs_db[ds.VERSIONS].count_documents({"document_id": doc_id}) == 5


# --- review fix D: cadence bootstrap + full-wipe guard ------------------------

def test_cadence_bootstrap_zero_version_manuscript_checkpoints(docs_db):
    """D1: a manuscript that has NEVER been versioned must still checkpoint —
    `latest is None` previously skipped the cadence entirely, so day-one
    writing had no safety net at all."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(100)}])      # first save: stored empty, no snap
    assert _auto_versions(ds, "p") == []
    ds.save_blocks("p", [{"text": _words(105)}])      # second save: bootstrap fires

    autos = _auto_versions(ds, "p")
    assert len(autos) == 1
    v = ds.get_version("p", autos[0]["number"])
    assert v["word_count"] == 100                      # pre-save state captured


def test_full_wipe_of_small_manuscript_always_snapshots(docs_db):
    """D2: wiping a <50-word manuscript can't meet max(50, 10%) — a full wipe
    (dropped == stored) must snapshot regardless of size."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(30)}])
    ds.snapshot("p", "baseline")                       # keep cadence quiet
    ds.save_blocks("p", [{"text": _words(25)}])        # small edit, no trigger
    assert _auto_versions(ds, "p") == []
    ds.save_blocks("p", [])                            # full wipe of 25 words < 50

    autos = _auto_versions(ds, "p")
    assert len(autos) == 1
    v = ds.get_version("p", autos[0]["number"])
    assert v["word_count"] == 25                       # pre-wipe state captured
    assert "before large deletion" in v["name"]
    assert v.get("auto_reason") == "deletion_guard"


# --- review fix E: per-reason retention pools ----------------------------------

def test_deletion_guard_snapshot_survives_25_cadence_writes(docs_db):
    """E: the disaster snapshot ("before large deletion") must NOT share the
    cadence pool — 25 later cadence checkpoints previously evicted it (~3.3h),
    defeating U2. deletion_guard rows get their own pool (keep 10)."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": _words(200)}])
    ds.save_blocks("p", [{"text": _words(5)}])         # large deletion -> guard snap
    guard = _auto_versions(ds, "p")
    assert len(guard) == 1
    guard_number = guard[0]["number"]

    stale = datetime.now(timezone.utc) - timedelta(minutes=11)
    for i in range(25):                                # 25 rolling cadence writes
        docs_db[ds.VERSIONS].update_many({}, {"$set": {"created_at": stale}})
        ds.save_blocks("p", [{"text": _words(5) + f" edit{i}"}])

    autos = _auto_versions(ds, "p")
    numbers = [v["number"] for v in autos]
    assert guard_number in numbers                     # guard SURVIVED
    cadence = [v for v in autos if v["number"] != guard_number]
    assert len(cadence) == 20                          # cadence pool still capped


def test_prune_pools_cadence_20_guard_10_legacy_counts_as_cadence(docs_db):
    from app.services import document_service as ds

    doc_id = "doc-pools"
    n = 1
    for _ in range(22):                                # 22 explicit cadence rows
        _seed_version(docs_db, ds, doc_id, n, "auto", auto_reason="cadence"); n += 1
    for _ in range(3):                                 # 3 legacy rows (no field)
        _seed_version(docs_db, ds, doc_id, n, "auto"); n += 1
    for _ in range(12):                                # 12 deletion_guard rows
        _seed_version(docs_db, ds, doc_id, n, "auto",
                      auto_reason="deletion_guard"); n += 1
    _seed_version(docs_db, ds, doc_id, n, "manual")

    ds._prune_auto_snapshots(doc_id)

    rows = list(docs_db[ds.VERSIONS].find({"document_id": doc_id, "kind": "auto"}))
    cadence = [v for v in rows if (v.get("auto_reason") or "cadence") == "cadence"]
    guard = [v for v in rows if v.get("auto_reason") == "deletion_guard"]
    assert len(cadence) == 20                          # 22+3 legacy -> newest 20
    assert len(guard) == 10                            # newest 10 guards
    assert docs_db[ds.VERSIONS].count_documents(
        {"document_id": doc_id, "kind": "manual"}) == 1


# --- review fix H: prune only after the CAS write succeeds ---------------------

def test_stale_save_does_not_prune(docs_db, monkeypatch):
    """H: a CAS-refused save must not prune history (the protective snapshot
    itself is fine — it's insurance — but side effects stop there)."""
    from app.services import document_service as ds

    first = ds.save_blocks("p", [{"text": _words(100)}])
    stale_token = first["updated_at"]
    ds.save_blocks("p", [{"text": _words(100) + " more"}])   # moves the stamp

    calls = []
    monkeypatch.setattr(ds, "_prune_auto_snapshots",
                        lambda *a, **k: calls.append(a) or 0)

    with pytest.raises(ds.StaleSaveError):
        ds.save_blocks("p", [{"text": _words(3)}],           # would trigger guard
                       expected_updated_at=stale_token)

    assert calls == []                                        # no prune on refusal


# --- review fix O: revert_ai_blocks gets insurance ------------------------------

def test_revert_ai_blocks_takes_insurance_snapshot(docs_db):
    """O: revert_ai_blocks full-array $sets the manuscript — it now snapshots
    first (auto/deletion_guard), same as apply_span/restore insurance."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "writer paragraph"}])
    _, ids = ds.append_ai_blocks("p", ["ai one", "ai two"], job_id="j1")

    ds.revert_ai_blocks("p", ids, ["ai one", "ai two"], ["pre gate"], job_id="j1")

    autos = _auto_versions(ds, "p")
    assert len(autos) == 1
    v = ds.get_version("p", autos[0]["number"])
    assert "before revert" in v["name"]
    assert v.get("auto_reason") == "deletion_guard"
    texts = [b["text"] for b in v["blocks"]]
    assert texts == ["writer paragraph", "ai one", "ai two"]  # pre-revert state


def test_snapshot_if_differs_retries_on_duplicate_version_number(docs_db, monkeypatch):
    """GW3 P0 review fix C: two concurrent snapshotters (autosave cadence vs
    accept-fix insurance) can allocate the same version number; the loser hits
    the unique (document_id, number) index. The insert must retry with a fresh
    number instead of 500-ing the writer's save (mongomock doesn't enforce the
    index, so the collision is simulated)."""
    from pymongo.errors import DuplicateKeyError

    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "hello world"}])
    manuscript = ds.get_or_create_manuscript("p")

    collection = docs_db[ds.VERSIONS]
    original_insert = collection.insert_one
    calls = {"n": 0}

    def racing_insert(record, *args, **kwargs):
        if calls["n"] == 0:
            calls["n"] += 1
            # a concurrent snapshot wins the number first
            original_insert({
                "_id": "thief", "document_id": manuscript["_id"], "project_id": "p",
                "number": record["number"], "name": "thief", "kind": "manual",
                "blocks": [], "word_count": 0,
            })
            raise DuplicateKeyError("dup (document_id, number)")
        return original_insert(record, *args, **kwargs)

    monkeypatch.setattr(collection, "insert_one", racing_insert)

    version = ds._snapshot_if_differs("p", "insurance", kind=VersionKind.AUTO)

    assert version is not None                      # the caller's snapshot landed
    assert version["kind"] == "auto"
    thief = docs_db[ds.VERSIONS].find_one({"_id": "thief"})
    assert version["number"] == thief["number"] + 1  # retried past the collision


# --- P4 Task 10: replace-all snapshot reason + its own retention pool ----------


def test_snapshot_replace_all_writes_auto_kind_and_reason(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "hello world"}])
    version = ds.snapshot("p", None, reason="replace_all")
    assert version["kind"] == "auto"
    assert version["auto_reason"] == "replace_all"


def test_snapshot_default_stays_manual_never_pruned(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "hello world"}])
    version = ds.snapshot("p", "my checkpoint")
    assert version["kind"] == "manual"
    assert "auto_reason" not in version or version.get("auto_reason") is None


def test_prune_replace_all_pool_independent_and_capped(docs_db):
    from app.services import document_service as ds

    doc_id = "doc-ra"
    # 12 replace_all autos → oldest 2 pruned (keep 10)
    for n in range(1, 13):
        _seed_version(docs_db, ds, doc_id, n, "auto", auto_reason="replace_all")
    # a full cadence pool + a full deletion_guard pool must stay untouched
    for n in range(13, 33):
        _seed_version(docs_db, ds, doc_id, n, "auto", auto_reason="cadence")
    for n in range(33, 43):
        _seed_version(docs_db, ds, doc_id, n, "auto", auto_reason="deletion_guard")
    _seed_version(docs_db, ds, doc_id, 43, "manual")

    pruned = ds._prune_auto_snapshots(doc_id)

    assert pruned == 2  # only the 2 oldest replace_all rows
    ra = list(docs_db[ds.VERSIONS].find(
        {"document_id": doc_id, "auto_reason": "replace_all"}))
    assert len(ra) == 10
    assert sorted(v["number"] for v in ra) == list(range(3, 13))  # oldest 2 gone
    # the other pools are untouched
    assert docs_db[ds.VERSIONS].count_documents(
        {"document_id": doc_id, "auto_reason": "cadence"}) == 20
    assert docs_db[ds.VERSIONS].count_documents(
        {"document_id": doc_id, "auto_reason": "deletion_guard"}) == 10
    assert docs_db[ds.VERSIONS].count_documents(
        {"document_id": doc_id, "kind": "manual"}) == 1


def test_replace_all_storm_prunes_itself_via_snapshot(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "hello world"}])
    for i in range(12):
        # mutate so each snapshot differs, then replace-all snapshot
        ds.save_blocks("p", [{"text": f"hello world {i}"}])
        ds.snapshot("p", None, reason="replace_all")

    ra = [v for v in ds.list_versions("p") if v.get("auto_reason") == "replace_all"]
    assert len(ra) == ds.AUTO_REPLACE_ALL_KEEP  # bounded to 10 even under a storm
