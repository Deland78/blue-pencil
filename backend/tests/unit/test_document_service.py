"""Tests for document_service — manuscript autosave/snapshot/diff/restore (Phase 1).

The service is the single read/write path for manuscript documents and their
version history (docs/fdd.md §2.2/§2.7/§6). Restore is the load-bearing
invariant: history only ever grows — restoring an old version creates a *new*
version, it never rewrites the past.
"""

import mongomock
import pytest

from app.core.database import db


@pytest.fixture()
def docs_db():
    """Point the global db at a fresh mongomock database (see test_ledger.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("documents_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def test_get_or_create_is_idempotent(docs_db):
    from app.services import document_service as ds

    m1 = ds.get_or_create_manuscript("p")
    m2 = ds.get_or_create_manuscript("p")

    assert m1["_id"] == m2["_id"]
    assert m1["kind"] == "manuscript"
    assert m1["version_count"] == 0
    assert docs_db.documents.count_documents({"project_id": "p", "kind": "manuscript"}) == 1


def test_get_or_create_self_heals_on_duplicate_key(docs_db, monkeypatch):
    """Two racing first-GETs (React StrictMode double-fire): the loser's insert
    hits the unique (project_id, kind) index — it must return the winner's doc,
    not 500. mongomock doesn't enforce unique indexes, so simulate the race by
    making insert_one land the winner's doc and then raise DuplicateKeyError."""
    from pymongo.errors import DuplicateKeyError

    from app.models.document import ManuscriptDoc
    from app.services import document_service as ds

    collection = docs_db[ds.DOCUMENTS]
    winner = ManuscriptDoc(project_id="p").model_dump(by_alias=True)
    original_insert = collection.insert_one

    def racing_insert(document, *args, **kwargs):
        original_insert(winner)  # the concurrent request wins the race
        raise DuplicateKeyError("dup")

    monkeypatch.setattr(collection, "insert_one", racing_insert)

    result = ds.get_or_create_manuscript("p")

    assert result["_id"] == winner["_id"]
    assert collection.count_documents({"project_id": "p", "kind": "manuscript"}) == 1


def test_save_blocks_recomputes_word_count(docs_db):
    from app.services import document_service as ds

    doc = ds.save_blocks("p", [{"text": "one two three"}, {"text": "four five"}])

    assert doc["word_count"] == 5
    assert len(doc["blocks"]) == 2
    assert doc["updated_at"] is not None
    assert ds.save_blocks("p", [{"text": ""}, {"text": "   \n\t "}])["word_count"] == 0


def test_save_blocks_rejects_invalid_block_shape(docs_db):
    from app.services import document_service as ds

    with pytest.raises(ValueError):
        ds.save_blocks("p", [{"type": "heading", "level": 9}])  # level out of 1..3

    # the manuscript exists (get-or-create ran) but nothing was written
    assert ds.get_or_create_manuscript("p")["blocks"] == []


def test_save_blocks_ignores_client_origin_on_known_ids(docs_db):
    """Server is the sole attribution authority: for an id already in the
    stored manuscript, the stored origin+job_id win — the client cannot launder
    AI text into writer text by editing the origin ATTR it posts up.

    Text is UNCHANGED here so this isolates the origin-authority rule from
    Task-3 claiming (editing an AI block's text DOES claim it to writer — see
    test_claiming.py::test_edited_ai_block_flips_wholly_to_writer_id_kept)."""
    from app.services import document_service as ds

    manuscript = ds.get_or_create_manuscript("p")
    # seed a stored AI block (with a job_id) directly, as fix-application will
    docs_db.documents.update_one(
        {"_id": manuscript["_id"]},
        {"$set": {"blocks": [
            {"id": "k1", "type": "paragraph", "origin": "ai_draft",
             "text": "the model wrote this", "level": None, "job_id": "job-9"},
        ]}},
    )

    doc = ds.save_blocks("p", [
        # client lies about origin + drops the job_id, but the text is unchanged
        {"id": "k1", "type": "paragraph", "origin": "writer",
         "text": "the model wrote this"},
    ])

    block = doc["blocks"][0]
    assert block["origin"] == "ai_draft"          # stored origin wins
    assert block["job_id"] == "job-9"             # stored job_id wins
    assert block["text"] == "the model wrote this"


def test_replace_driven_save_claims_ai_block(docs_db):
    """P4 Task 11 (DM4): a find-&-replace that edits the text of an AI-origin
    (``ai_edit``) block claims it — the save flips origin wholly to ``writer`` and
    drops the job_id. This is the SAME server-side claim path the manuscript F&R
    rides (the frontend only mirrors it via reconcileOrigins), so replacing inside
    a blue paragraph turns it black."""
    from app.services import document_service as ds

    manuscript = ds.get_or_create_manuscript("p")
    docs_db.documents.update_one(
        {"_id": manuscript["_id"]},
        {"$set": {"blocks": [
            {"id": "e1", "type": "paragraph", "origin": "ai_edit",
             "text": "the tide went out at dawn", "level": None, "job_id": "job-7"},
        ]}},
    )

    # a replace-all turned "dawn" into "dusk" inside the AI block
    doc = ds.save_blocks("p", [
        {"id": "e1", "type": "paragraph", "origin": "ai_edit",
         "text": "the tide went out at dusk", "job_id": "job-7"},
    ])

    block = doc["blocks"][0]
    assert block["text"] == "the tide went out at dusk"
    assert block["origin"] == "writer"     # replaced text claims the block
    assert block["job_id"] is None         # provenance released to the writer


def test_save_blocks_new_ids_default_writer(docs_db):
    """Ids not in the stored manuscript are writer prose by definition —
    origin forced to writer, job_id None, whatever the client claimed."""
    from app.services import document_service as ds

    doc = ds.save_blocks("p", [
        {"id": "new1", "origin": "ai_draft", "text": "client claims AI"},
        {"id": "new2", "origin": "ai_edit", "text": "client claims AI too"},
    ])

    for block in doc["blocks"]:
        assert block["origin"] == "writer"
        assert block["job_id"] is None


def test_snapshot_increments_number_and_copies_blocks(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a", "text": "hello world"}])
    v1 = ds.snapshot("p", "first")

    assert v1["number"] == 1
    assert v1["name"] == "first"
    assert v1["kind"] == "manual"
    assert v1["word_count"] == 2
    assert v1["blocks"][0]["text"] == "hello world"
    assert ds.get_or_create_manuscript("p")["version_count"] == 1

    # editing current must not mutate the captured version (copy, not reference)
    ds.save_blocks("p", [{"id": "a", "text": "hello world again now"}])
    v2 = ds.snapshot("p", "second")
    assert v2["number"] == 2
    assert ds.get_version("p", 1)["blocks"][0]["text"] == "hello world"


def test_snapshot_number_derives_from_existing_versions_not_counter(docs_db):
    """Crash-window safety: if a version insert landed but the counter update
    didn't, the next number must come from doc_versions, never the stale cache."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "hello"}])
    ds.snapshot("p", None)  # version 1, version_count -> 1
    manuscript = ds.get_or_create_manuscript("p")
    assert manuscript["version_count"] == 1

    # simulate a crash that persisted version 5 but never updated the counter
    docs_db.doc_versions.insert_one({
        "_id": "orphan5",
        "document_id": manuscript["_id"],
        "project_id": "p",
        "number": 5,
        "name": "v5",
        "kind": "manual",
        "blocks": [],
        "word_count": 0,
        "created_at": manuscript["updated_at"],
    })

    v = ds.snapshot("p", None)

    assert v["number"] == 6
    numbers = [d["number"] for d in docs_db.doc_versions.find({"document_id": manuscript["_id"]})]
    assert len(numbers) == len(set(numbers))  # no duplicate numbers, ever
    # counter cache caught up after the insert
    assert ds.get_or_create_manuscript("p")["version_count"] == 6


def test_snapshot_autonames_when_name_empty(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"text": "x"}])
    assert ds.snapshot("p", None)["name"] == "v1"
    assert ds.snapshot("p", "")["name"] == "v2"


def test_list_versions_newest_first_without_blocks(docs_db):
    from app.services import document_service as ds

    for i, name in enumerate(["v1", "v2", "v3"], start=1):
        ds.save_blocks("p", [{"text": f"para {i}"}])
        ds.snapshot("p", name)

    versions = ds.list_versions("p")
    assert [v["number"] for v in versions] == [3, 2, 1]
    assert versions[0]["name"] == "v3"
    assert all("blocks" not in v for v in versions)


def test_diff_marks_same_del_add_with_origin(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [
        {"id": "a", "text": "Alpha"},
        {"id": "b", "text": "Bravo"},
        {"id": "c", "text": "Charlie"},
    ])
    ds.snapshot("p", "v1")
    ds.save_blocks("p", [
        {"id": "a", "text": "Alpha"},
        {"id": "b2", "text": "Bravo revised"},
        {"id": "c", "text": "Charlie"},
    ])
    # save_blocks forces new ids to writer (server is the attribution authority),
    # so stamp the AI origin directly to model a fix-produced block before the
    # snapshot — the diff must surface that origin on the add op.
    manuscript = ds.get_or_create_manuscript("p")
    blocks = manuscript["blocks"]
    for blk in blocks:
        if blk["id"] == "b2":
            blk["origin"] = "ai_draft"
    docs_db.documents.update_one({"_id": manuscript["_id"]}, {"$set": {"blocks": blocks}})
    ds.snapshot("p", "v2")

    ops = ds.diff_versions("p", 1, 2)

    assert [o["op"] for o in ops] == ["same", "del", "add", "same"]
    assert ops[0] == {"op": "same", "text": "Alpha", "origin": "writer"}
    assert ops[1] == {"op": "del", "text": "Bravo", "origin": "writer"}
    assert ops[2] == {"op": "add", "text": "Bravo revised", "origin": "ai_draft"}
    assert ops[3] == {"op": "same", "text": "Charlie", "origin": "writer"}


def test_restore_creates_new_version_never_rewrites_history(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a", "text": "one"}, {"id": "b", "text": "two"}])
    ds.snapshot("p", "v1")  # version 1, version_count -> 1
    v1_blocks_before = ds.get_version("p", 1)["blocks"]

    # edit so current differs from the latest snapshot -> restore must auto-snapshot
    ds.save_blocks("p", [{"id": "a", "text": "one"}, {"id": "b", "text": "two edited"}])
    assert len(ds.list_versions("p")) == 1

    ds.restore("p", 1)

    versions = ds.list_versions("p")
    assert len(versions) == 3  # one auto-snapshot + the restore version
    assert [v["number"] for v in versions] == [3, 2, 1]

    by_number = {v["number"]: v for v in versions}
    assert by_number[2]["kind"] == "manual"
    assert by_number[2]["name"] == "v2 — autosaved before restore"
    assert by_number[3]["kind"] == "restore"
    assert by_number[3]["name"] == "v3 — restored from v1"

    # the restored-from version is untouched
    assert ds.get_version("p", 1)["blocks"] == v1_blocks_before

    # equal case: current now matches the latest version -> NO auto-snapshot
    ds.restore("p", 1)
    versions_final = ds.list_versions("p")
    assert len(versions_final) == 4  # only the restore version, +1
    assert versions_final[0]["number"] == 4
    assert versions_final[0]["kind"] == "restore"
    assert versions_final[0]["name"] == "v4 — restored from v1"


def test_restore_replaces_current_blocks(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a", "text": "original one"}, {"id": "b", "text": "original two"}])
    old = ds.snapshot("p", "v1")
    ds.save_blocks("p", [{"id": "a", "text": "changed"}])

    restored = ds.restore("p", 1)

    assert restored["blocks"] == old["blocks"]
    assert restored["word_count"] == old["word_count"]

    current = ds.get_or_create_manuscript("p")
    assert current["blocks"] == old["blocks"]
    assert current["word_count"] == old["word_count"]


def test_restore_refuses_when_manuscript_changed_under_it(docs_db, monkeypatch):
    """GW3 P0: a concurrent write landing between restore's read and its write
    must make restore refuse (StaleFixError), never silently clobber that write
    (parity with apply_span's CAS guard, commit 4ff4691). Simulate the racing
    write inside restore's read->write window by having the before-restore
    auto-snapshot bump the stored ``updated_at``."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a", "text": "original one two three"}])
    ds.snapshot("p", "v1")
    ds.save_blocks("p", [{"id": "a", "text": "writer kept editing"}])

    real_snapshot = ds._snapshot_if_differs

    def racing_snapshot(project_id, name, *args, **kwargs):
        result = real_snapshot(project_id, name, *args, **kwargs)
        # a concurrent writer autosaves in the window -> stamp moves
        ds.save_blocks("p", [{"id": "a", "text": "concurrent writer save"}])
        return result

    monkeypatch.setattr(ds, "_snapshot_if_differs", racing_snapshot)

    with pytest.raises(ds.StaleFixError):
        ds.restore("p", 1)

    # the concurrent writer's text survives — restore wrote NOTHING
    stored = ds.get_or_create_manuscript("p")
    assert stored["blocks"][0]["text"] == "concurrent writer save"
    # and no orphaned "restored from vN" history row was left behind
    assert not any("restored from" in v["name"] for v in ds.list_versions("p"))


def test_restore_survives_competing_version_number_steal(docs_db, monkeypatch):
    """GW3 P0 review fix B: a concurrent snapshot can steal the version number
    restore allocated WITHOUT bumping updated_at (version inserts don't touch
    the manuscript doc), so the CAS write passes but the history insert hits the
    unique (document_id, number) index. Restore must retry with a fresh number
    — never 500 AFTER the manuscript was already replaced."""
    from pymongo.errors import DuplicateKeyError

    from app.models.document import DocVersion
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a", "text": "original text here"}])
    ds.snapshot("p", "v1")
    ds.save_blocks("p", [{"id": "a", "text": "newer text"}])

    manuscript = ds.get_or_create_manuscript("p")
    collection = docs_db[ds.VERSIONS]
    original_insert = collection.insert_one
    calls = {"n": 0}

    def stealing_insert(record, *args, **kwargs):
        # steal the number the RESTORE-version insert wants (name marks it),
        # then raise as the unique index would (mongomock doesn't enforce it)
        if "restored from" in record.get("name", "") and calls["n"] == 0:
            calls["n"] += 1
            thief = DocVersion(
                document_id=manuscript["_id"], project_id="p",
                number=record["number"], name="thief", kind="manual",
                blocks=[], word_count=0,
            ).model_dump(by_alias=True)
            thief["kind"] = "manual"
            original_insert(thief)
            raise DuplicateKeyError("dup (document_id, number)")
        return original_insert(record, *args, **kwargs)

    monkeypatch.setattr(collection, "insert_one", stealing_insert)

    result = ds.restore("p", 1)

    assert result is not None
    assert [b["text"] for b in result["blocks"]] == ["original text here"]
    restored_rows = [v for v in ds.list_versions("p") if "restored from" in v["name"]]
    assert len(restored_rows) == 1                        # history row EXISTS
    thief_row = next(v for v in ds.list_versions("p") if v["name"] == "thief")
    assert restored_rows[0]["number"] == thief_row["number"] + 1   # retried past the steal
    current = ds.get_or_create_manuscript("p")
    assert current["version_count"] == restored_rows[0]["number"]  # no phantom count


# --- staleness token (Phase 4 J8 review fix 1a: manuscript save gains the same
# --- expected_updated_at CAS contract as concept_service.save_concept_blocks) --

def test_save_blocks_stale_token_raises_stale_save_error(docs_db):
    """A save carrying a token older than the stored ``updated_at`` must refuse
    (StaleSaveError) instead of $set-ing away whatever landed in between — e.g.
    an expand job's just-pushed ai_draft blocks."""
    from app.services import document_service as ds

    first = ds.save_blocks("p", [{"id": "a", "text": "writer text"}])
    stale_token = first["updated_at"]
    # Another write moves the stamp (an expand $push bumps updated_at the same way).
    ds.save_blocks("p", [{"id": "a", "text": "writer text"},
                         {"id": "ai1", "text": "pushed ai paragraph"}])

    with pytest.raises(ds.StaleSaveError):
        ds.save_blocks("p", [{"id": "a", "text": "writer text edited"}],
                       expected_updated_at=stale_token)

    # The refused save wrote NOTHING: the pushed block survives.
    stored = docs_db.documents.find_one({"project_id": "p", "kind": "manuscript"})
    assert [b["id"] for b in stored["blocks"]] == ["a", "ai1"]


def test_save_blocks_matching_token_lands_and_advances_stamp(docs_db):
    from app.services import document_service as ds

    first = ds.save_blocks("p", [{"id": "a", "text": "one"}])
    token = first["updated_at"]

    second = ds.save_blocks("p", [{"id": "a", "text": "one edited"}],
                            expected_updated_at=token)

    assert second["blocks"][0]["text"] == "one edited"
    assert second["updated_at"] != token  # the NEXT token moved


def test_save_blocks_without_token_stays_unconditional(docs_db):
    """Phase-1/2 compat: a token-less save is the historical unconditional PUT."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a", "text": "one"}])
    ds.save_blocks("p", [{"id": "a", "text": "two"}])  # no token — always lands
    stored = docs_db.documents.find_one({"project_id": "p", "kind": "manuscript"})
    assert stored["blocks"][0]["text"] == "two"


# --- apply_span CAS: the anchored-fix write must be atomic against a concurrent
# --- save landing between its read and its write (mirrors revert_ai_blocks). ---

def _seed_ai_block(docs_db, project_id="p", block_id="ai1", text="the quick brown fox"):
    """Seed a single ai_draft block (save_blocks forces new ids to writer, so
    stamp the AI origin directly)."""
    from app.services import document_service as ds

    ms = ds.save_blocks(project_id, [{"id": block_id, "text": text}])
    docs_db.documents.update_one(
        {"_id": ms["_id"]},
        {"$set": {"blocks": [{"id": block_id, "type": "paragraph", "origin": "ai_draft",
                              "text": text, "level": None, "job_id": "j1"}]}},
    )
    return docs_db.documents.find_one({"_id": ms["_id"]})


def test_apply_span_refuses_when_manuscript_changed_mid_apply(docs_db, monkeypatch):
    """apply_span reads the manuscript, splices, then writes. A concurrent writer
    save (or an expand $push) landing in that window must be REFUSED — the
    full-array $set would otherwise silently clobber it (data loss + attribution
    loss). Simulate the race by hooking the _snapshot_if_differs call apply_span
    makes between its read and its write."""
    from app.services import document_service as ds

    _seed_ai_block(docs_db)

    orig_snap = ds._snapshot_if_differs

    def racing_snapshot(project_id, name):
        result = orig_snap(project_id, name)
        # A concurrent autosave adds a writer block and moves updated_at, exactly
        # the window the CAS guard must catch.
        ds.save_blocks(project_id, [
            {"id": "ai1", "type": "paragraph", "origin": "ai_draft",
             "text": "the quick brown fox", "level": None, "job_id": "j1"},
            {"id": "w1", "text": "writer added this mid-apply"},
        ])
        return result

    monkeypatch.setattr(ds, "_snapshot_if_differs", racing_snapshot)

    with pytest.raises(ds.StaleFixError):
        ds.apply_span("p", block_id="ai1", start=4, end=9, matched_text="quick",
                      new_text="slow", job_id="j1", actor="ai", accepted=True)

    # The refused apply wrote NOTHING: the concurrent writer block survives and
    # the AI block is un-spliced.
    stored = docs_db.documents.find_one({"project_id": "p", "kind": "manuscript"})
    assert [b["id"] for b in stored["blocks"]] == ["ai1", "w1"]
    assert stored["blocks"][0]["text"] == "the quick brown fox"


def test_apply_span_succeeds_without_concurrent_write(docs_db):
    """No race: apply_span still applies the fix and advances the stamp."""
    from app.services import document_service as ds

    _seed_ai_block(docs_db)
    result = ds.apply_span("p", block_id="ai1", start=4, end=9, matched_text="quick",
                           new_text="slow", job_id="j1", actor="ai", accepted=True)

    texts = [b["text"] for b in result["blocks"]]
    assert texts == ["the ", "slow", " brown fox"]
