"""Tests for span-splice fix application + write rules (Phase 2, Task 3).

``apply_span`` applies a single anchored fix to one block, splicing it into up
to three blocks (prefix / new_text / suffix). The new middle is ``ai_edit``;
prefix/suffix keep the original origin+job_id. Write rules gate who may touch
what: an unaccepted AI fix may only edit AI-origin blocks. A staleness
precondition rejects fixes whose anchor no longer matches. Every apply first
auto-snapshots the current manuscript IFF it differs from the latest version.
"""

import mongomock
import pytest

from app.core.database import db


@pytest.fixture()
def docs_db():
    """Point the global db at a fresh mongomock database (see test_document_service.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("attribution_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def _seed(docs_db, ds, blocks):
    manuscript = ds.get_or_create_manuscript("p")
    docs_db.documents.update_one(
        {"_id": manuscript["_id"]}, {"$set": {"blocks": blocks}}
    )
    return manuscript


def _writer(bid, text):
    return {"id": bid, "type": "paragraph", "origin": "writer",
            "text": text, "level": None, "job_id": None}


def _ai(bid, text, origin="ai_draft", job_id="j0"):
    return {"id": bid, "type": "paragraph", "origin": origin,
            "text": text, "level": None, "job_id": job_id}


def test_ai_unaccepted_rejects_writer_block(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_writer("w1", "hello world")])
    with pytest.raises(ds.WriteRuleViolation):
        ds.apply_span("p", block_id="w1", start=0, end=5, matched_text="hello",
                      new_text="howdy", job_id="j1", actor="ai", accepted=False)


def test_ai_unaccepted_allows_ai_draft_block(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "hello world")])
    doc = ds.apply_span("p", block_id="a1", start=0, end=5, matched_text="hello",
                        new_text="howdy", job_id="j1", actor="ai", accepted=False)

    assert [b["text"] for b in doc["blocks"]] == ["howdy", " world"]
    assert doc["blocks"][0]["origin"] == "ai_edit"
    assert doc["blocks"][0]["job_id"] == "j1"
    # suffix keeps the original ai_draft origin + job_id
    assert doc["blocks"][1]["origin"] == "ai_draft"
    assert doc["blocks"][1]["job_id"] == "j0"


def test_accepted_splice_creates_ai_edit_middle_with_job_id(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_writer("w1", "the quick brown fox")])
    # accepted=True: the writer pressed Accept, so a writer block is allowed
    doc = ds.apply_span("p", block_id="w1", start=4, end=9, matched_text="quick",
                        new_text="slow", job_id="j5", actor="ai", accepted=True)

    assert [b["text"] for b in doc["blocks"]] == ["the ", "slow", " brown fox"]
    assert [b["origin"] for b in doc["blocks"]] == ["writer", "ai_edit", "writer"]
    assert doc["blocks"][1]["job_id"] == "j5"
    assert doc["blocks"][0]["job_id"] is None
    assert doc["blocks"][2]["job_id"] is None
    assert doc["word_count"] == 4


def test_first_segment_keeps_block_id(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_writer("w1", "the quick brown fox")])
    doc = ds.apply_span("p", block_id="w1", start=4, end=9, matched_text="quick",
                        new_text="slow", job_id="j5", actor="writer", accepted=True)

    # prefix present -> the FIRST segment (the prefix) keeps the original id
    assert doc["blocks"][0]["id"] == "w1"
    ids = [b["id"] for b in doc["blocks"]]
    assert len(set(ids)) == 3                 # the other two are fresh 12-hex ids
    assert all(len(i) == 12 for i in ids[1:])


def test_span_at_block_start_ai_edit_segment_keeps_id(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "hello world")])
    # start=0: no prefix -> the ai_edit middle is first, so IT keeps the id
    doc = ds.apply_span("p", block_id="a1", start=0, end=5, matched_text="hello",
                        new_text="howdy", job_id="j1", actor="ai", accepted=False)

    assert doc["blocks"][0]["id"] == "a1"
    assert doc["blocks"][0]["origin"] == "ai_edit"
    assert doc["blocks"][0]["job_id"] == "j1"
    assert doc["blocks"][1]["id"] != "a1"


def test_stale_matched_text_raises_stale_fix_error(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_writer("w1", "hello world")])
    with pytest.raises(ds.StaleFixError):
        ds.apply_span("p", block_id="w1", start=0, end=5, matched_text="HELLO",
                      new_text="x", job_id="j1", actor="writer", accepted=True)


def test_apply_unknown_block_raises_key_error(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_writer("w1", "hello world")])
    with pytest.raises(KeyError):
        ds.apply_span("p", block_id="nope", start=0, end=5, matched_text="hello",
                      new_text="x", job_id="j1", actor="writer", accepted=True)


def _assert_rejected_untouched(docs_db, ds, exc, **kwargs):
    """Attempt an apply_span expected to raise; assert the manuscript is
    byte-identical afterward and NO snapshot was created."""
    before = ds.get_or_create_manuscript("p")["blocks"]
    versions_before = len(ds.list_versions("p"))
    with pytest.raises(exc):
        ds.apply_span("p", **kwargs)
    assert ds.get_or_create_manuscript("p")["blocks"] == before
    assert len(ds.list_versions("p")) == versions_before


def test_apply_rejects_inverted_range(docs_db):
    """start > end with matched_text="" passes Python's forgiving slicing
    ("abcdef"[4:2] == "") and would splice DUPLICATED prose into the manuscript
    ("abcd|X|cdef" — "cd" appears twice)."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "abcdef")])
    _assert_rejected_untouched(
        docs_db, ds, ds.StaleFixError,
        block_id="a1", start=4, end=2, matched_text="",
        new_text="X", job_id="j1", actor="ai", accepted=False,
    )


def test_apply_rejects_out_of_range_offsets(docs_db):
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "short")])
    # negative start aliases from the end under Python slicing
    _assert_rejected_untouched(
        docs_db, ds, ds.StaleFixError,
        block_id="a1", start=-1, end=5, matched_text="t",
        new_text="X", job_id="j1", actor="ai", accepted=False,
    )
    # past-the-end offsets slice to "" and would silently append
    _assert_rejected_untouched(
        docs_db, ds, ds.StaleFixError,
        block_id="a1", start=400, end=400, matched_text="",
        new_text="X", job_id="j1", actor="ai", accepted=False,
    )


def test_apply_rejects_empty_matched_text(docs_db):
    """A fix always replaces SOME text; an empty anchor is malformed (and is
    exactly what lets inverted/out-of-range offsets slip past staleness)."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "hello world")])
    _assert_rejected_untouched(
        docs_db, ds, ds.StaleFixError,
        block_id="a1", start=3, end=3, matched_text="",
        new_text="X", job_id="j1", actor="ai", accepted=False,
    )


def test_deletion_fix_omits_empty_ai_edit_segment(docs_db):
    """new_text="" is a deletion: no ghost empty ai_edit block may persist —
    provenance for the deletion lives in the before-fix snapshot + ledger."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "the quick brown fox")])
    doc = ds.apply_span("p", block_id="a1", start=4, end=10, matched_text="quick ",
                        new_text="", job_id="j1", actor="ai", accepted=False)

    assert [b["text"] for b in doc["blocks"]] == ["the ", "brown fox"]
    assert all(b["text"] for b in doc["blocks"])            # no empty blocks
    assert all(b["origin"] == "ai_draft" for b in doc["blocks"])
    assert doc["blocks"][0]["id"] == "a1"                   # first segment keeps id


def test_whole_block_deletion_removes_block(docs_db):
    """start=0, end=len, new_text="" deletes the whole block — the manuscript
    shrinks by one block, no empty carcass left behind."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "delete me"), _writer("w1", "keep me")])
    doc = ds.apply_span("p", block_id="a1", start=0, end=9, matched_text="delete me",
                        new_text="", job_id="j1", actor="ai", accepted=False)

    assert len(doc["blocks"]) == 1
    assert doc["blocks"][0]["id"] == "w1"
    assert doc["word_count"] == 2


def test_whole_block_replace_single_ai_edit_keeps_id(docs_db):
    """start=0, end=len(text): a single ai_edit block, original id kept."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [_ai("a1", "hello world")])
    doc = ds.apply_span("p", block_id="a1", start=0, end=11, matched_text="hello world",
                        new_text="fully rewritten", job_id="j7", actor="ai", accepted=False)

    assert len(doc["blocks"]) == 1
    block = doc["blocks"][0]
    assert block["id"] == "a1"
    assert block["origin"] == "ai_edit"
    assert block["job_id"] == "j7"
    assert block["text"] == "fully rewritten"


def test_heading_edit_stays_one_block(docs_db):
    """GW3 P0: an edit inside a heading yields ONE heading block (prefix +
    new_text + suffix merged), not the 3-block split the paragraph path uses —
    splitting a heading tripled it in any TOC/outline render. Type + level are
    preserved; the whole heading becomes ai_edit (it can't be sub-attributed)
    with the fix's job_id stamped."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [{
        "id": "h1", "type": "heading", "origin": "ai_draft",
        "text": "The Long Chapter Title", "level": 2, "job_id": "j0",
    }])
    doc = ds.apply_span("p", block_id="h1", start=4, end=8, matched_text="Long",
                        new_text="Short", job_id="j1", actor="ai", accepted=False)

    assert len(doc["blocks"]) == 1
    b = doc["blocks"][0]
    assert b["id"] == "h1"                       # first segment keeps the id
    assert b["text"] == "The Short Chapter Title"
    assert b["type"] == "heading"
    assert b["level"] == 2
    assert b["origin"] == "ai_edit"
    assert b["job_id"] == "j1"


def test_heading_deletion_stays_one_block(docs_db):
    """A deletion inside a heading (empty new_text) also yields ONE merged
    heading (prefix + suffix), never a split."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [{
        "id": "h1", "type": "heading", "origin": "ai_draft",
        "text": "The Long Chapter Title", "level": 2, "job_id": "j0",
    }])
    doc = ds.apply_span("p", block_id="h1", start=4, end=9, matched_text="Long ",
                        new_text="", job_id="j1", actor="ai", accepted=False)

    assert len(doc["blocks"]) == 1
    b = doc["blocks"][0]
    assert b["text"] == "The Chapter Title"
    assert b["type"] == "heading"
    assert b["level"] == 2


def test_writer_heading_partial_edit_flips_whole_heading_to_ai_edit(docs_db):
    """ACCEPTED DESIGN — reviewed, deliberate tradeoff (Fable review
    2026-07-10): headings can't split (one semantic unit), so a PARTIAL
    accepted edit inside a WRITER-origin heading re-attributes the WHOLE
    heading to ai_edit — including the writer's untouched prefix/suffix
    words. The heading renders blue until the writer claims it back by
    editing it (block-granular claiming, save_blocks). The alternative —
    keeping origin=writer — would hide AI words in a writer-attributed
    block, which violates the attribution floor."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [{
        "id": "h1", "type": "heading", "origin": "writer",
        "text": "The Writer Owned Title", "level": 1, "job_id": None,
    }])
    doc = ds.apply_span("p", block_id="h1", start=4, end=10,
                        matched_text="Writer", new_text="Machine",
                        job_id="j9", actor="ai", accepted=True)

    assert len(doc["blocks"]) == 1
    b = doc["blocks"][0]
    assert b["text"] == "The Machine Owned Title"
    assert b["origin"] == "ai_edit"       # the WHOLE heading, prefix included
    assert b["job_id"] == "j9"
    assert b["type"] == "heading" and b["level"] == 1


def test_whole_heading_deletion_removes_block(docs_db):
    """Deleting a heading's entire text removes the block (no ghost heading)."""
    from app.services import document_service as ds

    _seed(docs_db, ds, [
        {"id": "h1", "type": "heading", "origin": "ai_draft",
         "text": "Doomed Heading", "level": 1, "job_id": "j0"},
        _ai("a1", "surviving body"),
    ])
    doc = ds.apply_span("p", block_id="h1", start=0, end=14,
                        matched_text="Doomed Heading", new_text="",
                        job_id="j1", actor="ai", accepted=False)

    assert [b["id"] for b in doc["blocks"]] == ["a1"]


def test_apply_snapshots_if_differs_no_duplicate_when_clean(docs_db):
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a1", "text": "hello world"}])
    _seed(docs_db, ds, [_ai("a1", "hello world")])   # stamp AI so unaccepted fix is allowed
    ds.snapshot("p", "v1")                            # current == latest -> "clean"
    assert len(ds.list_versions("p")) == 1

    # clean apply: current matches the latest version -> NO before-fix snapshot
    ds.apply_span("p", block_id="a1", start=0, end=5, matched_text="hello",
                  new_text="hi", job_id="j1", actor="ai", accepted=False)
    assert len(ds.list_versions("p")) == 1

    # now current differs from the latest version -> the next apply DOES snapshot
    ds.apply_span("p", block_id="a1", start=0, end=2, matched_text="hi",
                  new_text="hey", job_id="j2", actor="ai", accepted=False)
    versions = ds.list_versions("p")
    assert len(versions) == 2
    assert versions[0]["kind"] == "manual"
    assert versions[0]["name"] == "v2 — autosaved before fix"


def test_restore_still_green_after_helper_extraction(docs_db):
    """The auto-snapshot logic pulled out of restore into _snapshot_if_differs
    must preserve restore's behavior exactly."""
    from app.services import document_service as ds

    ds.save_blocks("p", [{"id": "a", "text": "one"}, {"id": "b", "text": "two"}])
    ds.snapshot("p", "v1")

    # current differs from latest -> restore auto-snapshots current first
    ds.save_blocks("p", [{"id": "a", "text": "one"}, {"id": "b", "text": "two edited"}])
    ds.restore("p", 1)

    versions = ds.list_versions("p")
    assert [v["number"] for v in versions] == [3, 2, 1]
    by_number = {v["number"]: v for v in versions}
    assert by_number[2]["kind"] == "manual"
    assert by_number[2]["name"] == "v2 — autosaved before restore"
    assert by_number[3]["kind"] == "restore"
    assert by_number[3]["name"] == "v3 — restored from v1"

    # equal case: current now matches the latest version -> NO auto-snapshot
    ds.restore("p", 1)
    final = ds.list_versions("p")
    assert len(final) == 4
    assert final[0]["number"] == 4
    assert final[0]["kind"] == "restore"
