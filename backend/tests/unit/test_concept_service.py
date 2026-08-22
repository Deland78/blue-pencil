"""Tests for concept_service — concept document + beats (Phase 4, J5).

The concept doc is a SECOND ``documents`` doc per project (``kind="concept"``),
distinct from the manuscript via the unique ``(project_id, kind)`` index. Its
block-save path is IDENTICAL in semantics to ``document_service.save_blocks``:
the server is the sole attribution authority (client origin ignored on known
ids; new ids default writer; block-granular claim flips an edited AI block
wholly to writer + clears job_id). No ``\\n`` may land in a ``Block.text``
(§6 invariant) — writer saves reject it; the AI seam (``append_ai_blocks``)
requires pre-split paragraphs.
"""

import mongomock
import pytest

from app.core.database import db


@pytest.fixture()
def docs_db():
    """Point the global db at a fresh mongomock database (see test_document_service.py)."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("concept_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


# --- get_or_create / get -----------------------------------------------------

def test_get_or_create_concept_is_idempotent_second_doc_kind_concept(docs_db):
    from app.services import concept_service as cs
    from app.services import document_service as ds

    # a manuscript already exists for the project — the concept doc must be a
    # SECOND, distinct document, not a collision with it.
    manuscript = ds.get_or_create_manuscript("p")

    c1 = cs.get_or_create_concept("p")
    c2 = cs.get_or_create_concept("p")

    assert c1["_id"] == c2["_id"]
    assert c1["kind"] == "concept"
    assert c1["_id"] != manuscript["_id"]
    assert c1["blocks"] == []
    assert c1["beats"] == []
    assert c1["source_session_ids"] == []
    # exactly one concept doc; the manuscript is untouched and still present
    assert docs_db.documents.count_documents({"project_id": "p", "kind": "concept"}) == 1
    assert docs_db.documents.count_documents({"project_id": "p", "kind": "manuscript"}) == 1
    # no ObjectId leakage — the stored _id is the model's hex string
    assert isinstance(c1["_id"], str)


def test_get_concept_returns_none_before_create(docs_db):
    from app.services import concept_service as cs

    assert cs.get_concept("nope") is None
    cs.get_or_create_concept("p")
    assert cs.get_concept("p") is not None


def test_get_or_create_self_heals_on_duplicate_key(docs_db, monkeypatch):
    """Concurrent first-access race: the loser's insert hits the unique
    (project_id, kind) index — it must re-read and return the winner's doc,
    not 500 (mongomock doesn't enforce unique indexes, so simulate)."""
    from pymongo.errors import DuplicateKeyError

    from app.models.story import ConceptDoc
    from app.services import concept_service as cs

    collection = docs_db[cs.DOCUMENTS]
    winner = ConceptDoc(project_id="p").model_dump(by_alias=True)
    original_insert = collection.insert_one

    def racing_insert(document, *args, **kwargs):
        original_insert(winner)  # the concurrent request wins
        raise DuplicateKeyError("dup")

    monkeypatch.setattr(collection, "insert_one", racing_insert)

    result = cs.get_or_create_concept("p")

    assert result["_id"] == winner["_id"]
    assert collection.count_documents({"project_id": "p", "kind": "concept"}) == 1


# --- save_concept_blocks: server origin authority ----------------------------

def test_save_concept_blocks_ignores_client_origin_on_known_ids(docs_db):
    """Server is the sole attribution authority: for an id already in the
    stored concept doc, the stored origin+job_id win — the client cannot
    launder AI concept text into writer text by editing the origin ATTR.
    Text is UNCHANGED so this isolates origin-authority from claiming."""
    from app.services import concept_service as cs

    concept = cs.get_or_create_concept("p")
    docs_db.documents.update_one(
        {"_id": concept["_id"]},
        {"$set": {"blocks": [
            {"id": "k1", "type": "paragraph", "origin": "ai_draft",
             "text": "the model crystallized this", "level": None, "job_id": "job-9"},
        ]}},
    )

    doc = cs.save_concept_blocks("p", [
        {"id": "k1", "type": "paragraph", "origin": "writer",
         "text": "the model crystallized this"},  # client lies, text unchanged
    ])

    block = doc["blocks"][0]
    assert block["origin"] == "ai_draft"      # stored origin wins
    assert block["job_id"] == "job-9"         # stored job_id wins
    assert block["text"] == "the model crystallized this"


def test_save_concept_blocks_new_ids_default_writer(docs_db):
    """Ids not in the stored concept doc are writer prose by definition —
    origin forced writer, job_id None, whatever the client claimed."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc = cs.save_concept_blocks("p", [
        {"id": "new1", "origin": "ai_draft", "text": "client claims AI"},
        {"id": "new2", "origin": "ai_edit", "text": "client claims AI too"},
    ])

    for block in doc["blocks"]:
        assert block["origin"] == "writer"
        assert block["job_id"] is None


def test_edited_ai_concept_block_claims_to_writer(docs_db):
    """Block-granular claim parity with document_service: editing an AI block's
    TEXT flips it wholly to writer + clears job_id (id kept, no split), while an
    UNCHANGED sibling AI block keeps its origin — proving block granularity."""
    from app.services import concept_service as cs

    concept = cs.get_or_create_concept("p")
    docs_db.documents.update_one(
        {"_id": concept["_id"]},
        {"$set": {"blocks": [
            {"id": "k1", "type": "paragraph", "origin": "ai_draft",
             "text": "first AI paragraph", "level": None, "job_id": "job-9"},
            {"id": "k2", "type": "paragraph", "origin": "ai_draft",
             "text": "second AI paragraph", "level": None, "job_id": "job-9"},
        ]}},
    )

    doc = cs.save_concept_blocks("p", [
        # k1 edited -> claimed; k2 byte-identical -> untouched
        {"id": "k1", "origin": "ai_draft", "text": "first AI paragraph, now mine"},
        {"id": "k2", "origin": "ai_draft", "text": "second AI paragraph"},
    ])

    by_id = {b["id"]: b for b in doc["blocks"]}
    assert len(doc["blocks"]) == 2                 # no splitting
    assert by_id["k1"]["origin"] == "writer"       # claimed
    assert by_id["k1"]["job_id"] is None
    assert by_id["k1"]["text"] == "first AI paragraph, now mine"
    assert by_id["k2"]["origin"] == "ai_draft"     # sibling untouched — granularity
    assert by_id["k2"]["job_id"] == "job-9"


def test_save_concept_blocks_recomputes_word_count(docs_db):
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc = cs.save_concept_blocks("p", [{"text": "one two three"}, {"text": "four five"}])
    assert doc["word_count"] == 5
    assert doc["updated_at"] is not None


def test_save_concept_blocks_splits_blank_line_into_siblings(docs_db):
    """§6 no-\\n invariant is now enforced by AUTO-SPLIT, not rejection (GW3.1 #4).
    A block whose text contains a blank line is split into sibling paragraph
    blocks (parity with split_paragraphs). The FIRST fragment keeps the original
    id so origin authority still resolves against the stored block; later
    fragments get FRESH ids (unknown → writer prose). No \\n survives; no dup id.
    """
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc = cs.save_concept_blocks("p", [{"id": "b1", "text": "Para one.\n\nPara two."}])
    assert [b["text"] for b in doc["blocks"]] == ["Para one.", "Para two."]
    ids = [b["id"] for b in doc["blocks"]]
    assert ids[0] == "b1"                       # first fragment keeps the id
    assert ids[1] != "b1"                        # later fragment gets a fresh id
    assert len(set(ids)) == 2                    # never a duplicate id
    assert all("\n" not in b["text"] for b in doc["blocks"])


def test_save_concept_blocks_single_newline_merges_to_space(docs_db):
    """A single \\n is a soft wrap, not a paragraph break: split_paragraphs joins
    it with a space, so one block stays one block (and no \\n survives)."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc = cs.save_concept_blocks("p", [{"id": "b1", "text": "line one\nline two"}])
    assert [b["text"] for b in doc["blocks"]] == ["line one line two"]
    assert all("\n" not in b["text"] for b in doc["blocks"])


def test_heading_block_with_blank_line_splits_to_paragraph_fragments():
    """A heading block that contains a blank line splits into a heading (fragment
    0, id/type/level kept) plus PARAGRAPH fragments (GW3.2 r3) — not N headings.
    model_copy used to preserve type=heading, yielding two H1s for one paste."""
    from app.models.document import Block, BlockType, Origin
    from app.services import concept_service

    blocks = [Block(type=BlockType.HEADING, level=1, origin=Origin.WRITER,
                    text="Title\n\nFirst body paragraph")]
    out = concept_service._expand_newline_blocks(blocks)
    assert [b.type for b in out] == [BlockType.HEADING, BlockType.PARAGRAPH]  # not two H1s
    assert out[0].id == blocks[0].id          # fragment 0 keeps id + type
    assert out[1].id != blocks[0].id          # later fragments are fresh writer blocks


def test_save_concept_blocks_refuses_stale_expected_updated_at(docs_db):
    """Staleness precondition (review finding 1): the Story rail autosaves the
    list it HOLDS — if crystallize appended an AI section since the rail last
    read, a $set of the stale list would silently delete that section (defeats
    §1.2 append-never-overwrite). With expected_updated_at supplied and stale,
    the save must be refused and the AI section must survive."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    rail_view = cs.save_concept_blocks("p", [{"id": "w1", "text": "writer prose"}])
    stale_stamp = rail_view["updated_at"]

    # crystallize lands between the rail's read and its next autosave
    cs.append_ai_blocks("p", ["AI paragraph."], job_id="j1", heading="From the jazz session")

    with pytest.raises(cs.StaleSaveError):
        cs.save_concept_blocks(
            "p",
            [{"id": "w1", "text": "writer prose, edited"}],  # the rail's stale list
            expected_updated_at=stale_stamp,
        )

    # the AI section survived the refused save
    doc = cs.get_concept("p")
    texts = [b["text"] for b in doc["blocks"]]
    assert "From the jazz session" in texts
    assert "AI paragraph." in texts


def test_save_concept_blocks_with_matching_updated_at_succeeds(docs_db):
    """Fresh save: an expected_updated_at matching the stored stamp passes the
    precondition and the save lands normally."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc = cs.save_concept_blocks("p", [{"id": "w1", "text": "writer prose"}])

    saved = cs.save_concept_blocks(
        "p",
        [{"id": "w1", "text": "writer prose, edited"}],
        expected_updated_at=doc["updated_at"],
    )
    assert saved["blocks"][0]["text"] == "writer prose, edited"


# --- append_ai_blocks: the J4 (crystallize) seam ------------------------------

def test_append_ai_blocks_appends_after_existing_with_heading_and_returns_ids(docs_db):
    """The never-overwrite seam: append origin=ai_draft blocks (optionally under
    a heading) AFTER whatever is already in the doc; return the new ids in order."""
    from app.services import concept_service as cs

    concept = cs.get_or_create_concept("p")
    docs_db.documents.update_one(
        {"_id": concept["_id"]},
        {"$set": {"blocks": [
            {"id": "old1", "type": "paragraph", "origin": "writer",
             "text": "pre-existing writer prose", "level": None, "job_id": None},
        ]}},
    )

    doc, new_ids = cs.append_ai_blocks(
        "p", ["First new paragraph.", "Second new paragraph."],
        job_id="job-x", heading="From the jazz session",
    )

    blocks = doc["blocks"]
    assert len(blocks) == 4                        # old + heading + 2
    assert blocks[0]["id"] == "old1"               # existing preserved verbatim
    assert blocks[0]["origin"] == "writer"
    assert blocks[0]["text"] == "pre-existing writer prose"
    # heading block
    assert blocks[1]["type"] == "heading"
    assert blocks[1]["text"] == "From the jazz session"
    assert blocks[1]["origin"] == "ai_draft"
    assert blocks[1]["job_id"] == "job-x"
    # body blocks
    assert blocks[2]["text"] == "First new paragraph."
    assert blocks[2]["origin"] == "ai_draft"
    assert blocks[2]["job_id"] == "job-x"
    assert blocks[3]["text"] == "Second new paragraph."
    # new_ids are the heading + body ids in insertion order
    assert new_ids == [blocks[1]["id"], blocks[2]["id"], blocks[3]["id"]]


def test_append_ai_blocks_preserves_existing_blocks_verbatim(docs_db):
    """Never-overwrite: a second append leaves the first append's blocks intact."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc1, ids1 = cs.append_ai_blocks("p", ["Alpha."], job_id="j1")
    first_snapshot = [dict(b) for b in doc1["blocks"]]

    doc2, ids2 = cs.append_ai_blocks("p", ["Bravo."], job_id="j2", heading="Round two")

    # first append's block(s) untouched at the front
    assert doc2["blocks"][:len(first_snapshot)] == first_snapshot
    assert doc2["blocks"][-1]["text"] == "Bravo."
    assert set(ids1).isdisjoint(ids2)


def test_append_ai_blocks_no_heading(docs_db):
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc, new_ids = cs.append_ai_blocks("p", ["Solo paragraph."], job_id="j")
    assert len(doc["blocks"]) == 1
    assert doc["blocks"][0]["type"] == "paragraph"
    assert new_ids == [doc["blocks"][0]["id"]]


def test_append_ai_blocks_rejects_embedded_newline(docs_db):
    """texts must be PRE-SPLIT paragraphs — an embedded \\n is a caller bug."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    with pytest.raises((ValueError, AssertionError)):
        cs.append_ai_blocks("p", ["good", "bad\nsplit"], job_id="j")


def test_append_ai_blocks_uses_push_never_full_blocks_set(docs_db, monkeypatch):
    """Review finding 2: the append comes from the JOB thread — a full-array
    $set would revert a writer save landing in the read-modify-write window.
    The append must be a $push ($each); no update may $set the whole "blocks"
    array. (word_count/updated_at may be $set separately — display cache.)"""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    collection = docs_db[cs.DOCUMENTS]
    original_update = collection.update_one
    updates = []

    def spying_update(filter, update, *args, **kwargs):
        updates.append(update)
        return original_update(filter, update, *args, **kwargs)

    monkeypatch.setattr(collection, "update_one", spying_update)

    cs.append_ai_blocks("p", ["Alpha.", "Bravo."], job_id="j", heading="H")

    assert updates, "append made no update"
    for update in updates:
        assert "blocks" not in update.get("$set", {}), (
            "append_ai_blocks must never $set the full blocks array"
        )
    assert any("blocks" in u.get("$push", {}) for u in updates)


def test_append_ai_blocks_survives_interleaved_writer_save(docs_db, monkeypatch):
    """A writer save that lands between the job's read and its append write
    must survive: $push appends without touching existing elements."""
    from app.services import concept_service as cs

    concept = cs.get_or_create_concept("p")
    docs_db.documents.update_one(
        {"_id": concept["_id"]},
        {"$set": {"blocks": [
            {"id": "w1", "type": "paragraph", "origin": "writer",
             "text": "original writer text", "level": None, "job_id": None},
        ]}},
    )

    collection = docs_db[cs.DOCUMENTS]
    original_update = collection.update_one
    fired = {"done": False}

    def racing_update(filter, update, *args, **kwargs):
        if "$push" in update and not fired["done"]:
            fired["done"] = True
            # the writer's autosave lands just before the job's append write
            original_update(
                {"_id": concept["_id"], "blocks.id": "w1"},
                {"$set": {"blocks.$.text": "writer edited mid-append"}},
            )
        return original_update(filter, update, *args, **kwargs)

    monkeypatch.setattr(collection, "update_one", racing_update)

    doc, new_ids = cs.append_ai_blocks("p", ["AI paragraph."], job_id="j")

    by_id = {b["id"]: b for b in doc["blocks"]}
    assert by_id["w1"]["text"] == "writer edited mid-append"  # writer save survived
    assert doc["blocks"][-1]["text"] == "AI paragraph."       # append landed too
    assert len(new_ids) == 1


def test_append_push_carries_updated_at_so_stale_save_refused_mid_append(docs_db, monkeypatch):
    """Re-review finding: if the $push left updated_at unchanged until the
    follow-up $set, a rail autosave holding a pre-append token would PASS the
    staleness filter in the window between the two round-trips and its
    full-array $set would delete the just-pushed AI section. The token bump
    must ride ON the $push op itself; the follow-up may only refresh
    word_count. Simulated by dropping the follow-up entirely (mid-window)."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    rail_view = cs.save_concept_blocks("p", [{"id": "w1", "text": "writer prose"}])
    stale_stamp = rail_view["updated_at"]     # token taken BEFORE the append

    collection = docs_db[cs.DOCUMENTS]
    original_update = collection.update_one
    push_updates = []

    class _NoOpResult:
        matched_count = 1
        modified_count = 0

    def gated_update(filter, update, *args, **kwargs):
        set_fields = update.get("$set", {})
        if "$push" in update and "blocks" in update["$push"]:
            push_updates.append(update)
        elif "word_count" in set_fields and "blocks" not in set_fields:
            # the follow-up display-cache refresh: DROP it — we are testing
            # the window between the push and this second round-trip
            return _NoOpResult()
        return original_update(filter, update, *args, **kwargs)

    monkeypatch.setattr(collection, "update_one", gated_update)

    cs.append_ai_blocks("p", ["AI paragraph."], job_id="j1", heading="From the jazz session")

    # the $push op itself must carry the token bump
    assert push_updates, "append made no $push"
    assert "updated_at" in push_updates[0].get("$set", {}), (
        "the $push op must $set updated_at atomically with the append"
    )

    # even mid-window (follow-up never ran), the stale autosave is refused
    with pytest.raises(cs.StaleSaveError):
        cs.save_concept_blocks(
            "p",
            [{"id": "w1", "text": "writer prose, edited"}],
            expected_updated_at=stale_stamp,
        )
    texts = [b["text"] for b in cs.get_concept("p")["blocks"]]
    assert "AI paragraph." in texts           # the AI section survived


# --- source sessions ----------------------------------------------------------

def test_add_source_session_appends(docs_db):
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    cs.add_source_session("p", "sess-1")
    cs.add_source_session("p", "sess-2")

    doc = cs.get_concept("p")
    assert doc["source_session_ids"] == ["sess-1", "sess-2"]


# --- beats: add / edit / reorder / delete ------------------------------------

def test_beats_add_edit_reorder_delete(docs_db):
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")

    b1 = cs.add_beat("p", "Opening", "the hook")
    b2 = cs.add_beat("p", "Midpoint")
    b3 = cs.add_beat("p", "Climax")
    assert b1["title"] == "Opening"
    assert b1["summary"] == "the hook"
    assert b1["status"] == "idea"

    # edit — title/summary/status/order
    edited = cs.update_beat("p", b2["id"], title="The Turn", summary="everything shifts")
    assert edited["title"] == "The Turn"
    assert edited["summary"] == "everything shifts"
    # editing an unknown beat returns None
    assert cs.update_beat("p", "nope", title="x") is None

    # reorder — full id set, new order
    reordered = cs.reorder_beats("p", [b3["id"], b1["id"], b2["id"]])
    assert [b["id"] for b in reordered] == [b3["id"], b1["id"], b2["id"]]
    assert [b["order"] for b in reordered] == [0, 1, 2]

    # reorder refuses on an id-set mismatch (missing / extra / unknown id)
    assert cs.reorder_beats("p", [b3["id"], b1["id"]]) is None            # missing one
    assert cs.reorder_beats("p", [b3["id"], b1["id"], b2["id"], "x"]) is None  # extra

    # delete
    assert cs.delete_beat("p", b1["id"]) is True
    assert cs.delete_beat("p", b1["id"]) is False   # already gone
    remaining = {b["id"] for b in cs.get_concept("p")["beats"]}
    assert remaining == {b2["id"], b3["id"]}


def test_beat_status_advisory_only(docs_db):
    """Any BeatStatus is accepted with NO transition rules (status is advisory,
    FDD §2.4) — idea -> done directly, done -> idea backwards, both fine."""
    from app.models.story import BeatStatus
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    beat = cs.add_beat("p", "Beat")

    for status in (BeatStatus.DONE, BeatStatus.IDEA, BeatStatus.DRAFTED, BeatStatus.IDEA):
        updated = cs.update_beat("p", beat["id"], status=status.value)
        assert updated["status"] == status.value


def test_add_beat_orders_sequentially(docs_db):
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "one")
    b2 = cs.add_beat("p", "two")
    b3 = cs.add_beat("p", "three")
    assert [b1["order"], b2["order"], b3["order"]] == [0, 1, 2]


def test_add_beat_after_delete_yields_unique_max_order(docs_db):
    """Review finding 3: order=len(beats) collides after a delete — deleting
    order-0 from [0,1,2] then adding must NOT create a second order-2 beat.
    New beats take max(existing order)+1."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "one")     # order 0
    cs.add_beat("p", "two")          # order 1
    cs.add_beat("p", "three")        # order 2
    assert cs.delete_beat("p", b1["id"]) is True

    b4 = cs.add_beat("p", "four")

    assert b4["order"] == 3          # max+1, not len(beats)==2
    orders = [b["order"] for b in cs.get_concept("p")["beats"]]
    assert len(orders) == len(set(orders))   # unique — stable sort


def test_append_expanded_job_to_beat(docs_db):
    """J6 seam: expand records its job id on the beat it drafted from."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    beat = cs.add_beat("p", "Beat")

    cs.append_expanded_job("p", beat["id"], "expand-job-1")
    cs.append_expanded_job("p", beat["id"], "expand-job-2")

    stored = next(b for b in cs.get_concept("p")["beats"] if b["id"] == beat["id"])
    assert stored["expanded_job_ids"] == ["expand-job-1", "expand-job-2"]


# --- beats: job-thread writes must not clobber a concurrent rail edit ---------
#
# CONFIRMED data-loss race. append_expanded_job and update_beat(status=...) are
# the two beat writes story_expand.expand_beat performs on the JOB thread as it
# finishes. The old code read the whole beats array and $set it back wholesale;
# a beat the writer ADDED in the Story rail between that read and that write was
# silently overwritten out of existence. The finishing writes must be TARGETED
# to the one beat they touch (positional `$` on the matched beats.id), so a
# concurrent rail add/move survives. (Mirrors why append_ai_blocks uses $push.)

def _arm_rail_add_before_first_write(docs_db, monkeypatch, add_title):
    """Land a concurrent rail ``add_beat`` in the window between the next beat
    write's read and its DB write. Returns a callable that arms the injection.

    The beat write functions re-read via ``get_or_create_concept`` (a
    ``find_one`` — no ``update_one``), so the FIRST ``update_one`` after arming
    is the write under test. Injecting the rail add just before it reproduces a
    writer autosave landing mid-call. One-shot (guarded), and the injected
    ``add_beat``'s own write is let through untouched."""
    from app.services import concept_service as cs

    collection = docs_db[cs.DOCUMENTS]
    original_update = collection.update_one
    state = {"armed": False, "fired": False}

    def racing_update(filter, update, *args, **kwargs):
        if state["armed"] and not state["fired"]:
            state["fired"] = True
            cs.add_beat("p", add_title)        # the rail edit lands in the window
        return original_update(filter, update, *args, **kwargs)

    monkeypatch.setattr(collection, "update_one", racing_update)
    return state


def test_append_expanded_job_survives_concurrent_rail_beat_add(docs_db, monkeypatch):
    """A rail beat-add landing between append_expanded_job's read and its write
    must survive. RED against the old full-array $set (the added beat is dropped);
    GREEN once the write is a targeted positional $set on the matched beat."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "Opening")          # the beat the expand drafted from
    state = _arm_rail_add_before_first_write(docs_db, monkeypatch, "Writer added mid-expand")

    state["armed"] = True
    cs.append_expanded_job("p", b1["id"], "expand-job-1")
    state["armed"] = False

    beats = cs.get_concept("p")["beats"]
    titles = [b["title"] for b in beats]
    assert "Writer added mid-expand" in titles                # rail add survived
    b1_stored = next(b for b in beats if b["id"] == b1["id"])
    assert b1_stored["expanded_job_ids"] == ["expand-job-1"]  # job write landed too


def test_update_beat_status_survives_concurrent_rail_beat_add(docs_db, monkeypatch):
    """expand advances the beat to status=DRAFTED via update_beat on the job
    thread. A rail beat-add landing between update_beat's read and its write must
    survive — RED against the old full-array $set, GREEN with the positional
    $set."""
    from app.models.story import BeatStatus
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "Opening")
    state = _arm_rail_add_before_first_write(docs_db, monkeypatch, "Writer added mid-expand")

    state["armed"] = True
    updated = cs.update_beat("p", b1["id"], status=BeatStatus.DRAFTED.value)
    state["armed"] = False

    assert updated["status"] == "drafted"
    beats = cs.get_concept("p")["beats"]
    titles = [b["title"] for b in beats]
    assert "Writer added mid-expand" in titles                # rail add survived
    b1_stored = next(b for b in beats if b["id"] == b1["id"])
    assert b1_stored["status"] == "drafted"                   # job write landed too


# --- beats: REVERSE direction — a rail edit must not clobber a job-thread write --
#
# Round-1 closed the JOB→rail direction (targeted update_beat / append_expanded_job).
# But the RAIL structural mutations (add_beat / reorder_beats / delete_beat) still
# wrote the whole array via a full-array $set from a stale read, leaving the REVERSE
# interleaving open: a rail reorder/add/delete that read BEFORE the job's positional
# status/expanded_job_ids writes and saved AFTER them reverted the beat's status
# (DRAFTED→prior) and dropped its expanded_job_ids provenance. These tests pin the
# rail writes as targeted (RED against the old full-array $set; GREEN after).

def _arm_job_writes_before_first_write(docs_db, monkeypatch, beat_id, expand_job_id):
    """Land the expand job's FINISHING beat writes (append_expanded_job +
    update_beat status=DRAFTED) in the window between the next rail mutation's
    read and its DB write. Returns a state dict; set ``state["armed"]`` True
    around the rail call under test.

    The rail mutation re-reads via ``get_or_create_concept`` (a ``find_one`` — no
    ``update_one``), so the FIRST ``update_one`` after arming is the rail write
    under test; injecting the job writes just before it reproduces the job thread
    finishing mid-call. One-shot (guarded); the injected job writes' own
    ``update_one`` calls are let through untouched."""
    from app.models.story import BeatStatus
    from app.services import concept_service as cs

    collection = docs_db[cs.DOCUMENTS]
    original_update = collection.update_one
    state = {"armed": False, "fired": False}

    def racing_update(filter, update, *args, **kwargs):
        if state["armed"] and not state["fired"]:
            state["fired"] = True
            # the expand job's two finishing beat writes land in the window
            cs.append_expanded_job("p", beat_id, expand_job_id)
            cs.update_beat("p", beat_id, status=BeatStatus.DRAFTED.value)
        return original_update(filter, update, *args, **kwargs)

    monkeypatch.setattr(collection, "update_one", racing_update)
    return state


def test_reorder_beats_survives_concurrent_job_status_and_expand_writes(docs_db, monkeypatch):
    """THE reverse race: a rail reorder that read the beats BEFORE the expand
    job's positional status + expanded_job_ids writes, and saves AFTER them, must
    NOT revert those fields. RED against the old full-array $set (reorder writes
    back its stale snapshot → status back to idea, expanded_job_ids dropped);
    GREEN once reorder writes ONLY each beat's positional `order`."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "Opening")          # order 0 — the beat the expand drafts
    b2 = cs.add_beat("p", "Midpoint")         # order 1
    state = _arm_job_writes_before_first_write(docs_db, monkeypatch, b1["id"], "expand-job-1")

    # rail reorders b1 to the back while the job writes land mid-call
    state["armed"] = True
    reordered = cs.reorder_beats("p", [b2["id"], b1["id"]])
    state["armed"] = False
    assert state["fired"], "job writes were not injected — test did not exercise the race"

    # the reorder itself took effect
    assert [b["id"] for b in reordered] == [b2["id"], b1["id"]]
    assert [b["order"] for b in reordered] == [0, 1]

    # AND the concurrent job's writes to b1 survived the reorder
    stored = {b["id"]: b for b in cs.get_concept("p")["beats"]}
    assert stored[b1["id"]]["status"] == "drafted"                    # not reverted to idea
    assert stored[b1["id"]]["expanded_job_ids"] == ["expand-job-1"]   # provenance kept
    assert stored[b1["id"]]["order"] == 1                             # reorder applied


def test_add_beat_survives_concurrent_job_status_and_expand_writes(docs_db, monkeypatch):
    """A rail add that read BEFORE the job's positional writes and saves AFTER
    must not revert them. RED against the old full-array $set; GREEN once add is
    a targeted $push of the one new beat."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "Opening")
    state = _arm_job_writes_before_first_write(docs_db, monkeypatch, b1["id"], "expand-job-1")

    state["armed"] = True
    added = cs.add_beat("p", "Writer added late")
    state["armed"] = False
    assert state["fired"]

    stored = {b["id"]: b for b in cs.get_concept("p")["beats"]}
    assert added["id"] in stored                                     # the add landed
    assert stored[b1["id"]]["status"] == "drafted"                   # job write not reverted
    assert stored[b1["id"]]["expanded_job_ids"] == ["expand-job-1"]


def test_delete_beat_survives_concurrent_job_status_and_expand_writes(docs_db, monkeypatch):
    """A rail delete of beat A that read BEFORE the job's positional writes to a
    DIFFERENT beat B and saves AFTER must not revert B. RED against the old
    full-array $set; GREEN once delete is a targeted $pull by id."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "Opening")          # the expand job drafts from b1
    b2 = cs.add_beat("p", "To delete")        # the rail deletes b2
    state = _arm_job_writes_before_first_write(docs_db, monkeypatch, b1["id"], "expand-job-1")

    state["armed"] = True
    assert cs.delete_beat("p", b2["id"]) is True
    state["armed"] = False
    assert state["fired"]

    stored = {b["id"]: b for b in cs.get_concept("p")["beats"]}
    assert b2["id"] not in stored                                    # the delete landed
    assert stored[b1["id"]]["status"] == "drafted"                   # job write not reverted
    assert stored[b1["id"]]["expanded_job_ids"] == ["expand-job-1"]


def _spy_updates(docs_db, monkeypatch):
    from app.services import concept_service as cs

    collection = docs_db[cs.DOCUMENTS]
    original_update = collection.update_one
    updates = []

    def spying_update(filter, update, *args, **kwargs):
        updates.append(update)
        return original_update(filter, update, *args, **kwargs)

    monkeypatch.setattr(collection, "update_one", spying_update)
    return updates


def test_rail_beat_mutations_never_full_array_set(docs_db, monkeypatch):
    """No rail beat mutation may $set the whole `beats` array — each must be a
    targeted op ($push for add, $pull for delete, positional beats.$.order for
    reorder). A full-array $set is what let a stale rail read revert a job write."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b1 = cs.add_beat("p", "one")
    b2 = cs.add_beat("p", "two")

    updates = _spy_updates(docs_db, monkeypatch)
    b3 = cs.add_beat("p", "three")
    cs.reorder_beats("p", [b2["id"], b1["id"], b3["id"]])   # all ids — a real reorder
    cs.delete_beat("p", b1["id"])

    assert updates, "no rail writes captured"
    for update in updates:
        assert "beats" not in update.get("$set", {}), (
            "rail beat mutation must never $set the full beats array"
        )
    # and the ops used the targeted shapes
    assert any("beats" in u.get("$push", {}) for u in updates), "add_beat should $push"
    assert any("beats" in u.get("$pull", {}) for u in updates), "delete_beat should $pull"
    assert any(
        any(k.startswith("beats.$.order") for k in u.get("$set", {})) for u in updates
    ), "reorder_beats should positional-$set beats.$.order"


# --- Outline (GW3.5 A1): kind, insert-between, sort tiebreak, token decouple ---

def test_add_beat_stores_kind_default_beat_and_scene(docs_db):
    """A beat defaults to kind='beat' (legacy rows were story beats); a scene is
    explicit."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    b = cs.add_beat("p", "a beat")
    s = cs.add_beat("p", "a scene", kind="scene")
    assert b["kind"] == "beat"
    assert s["kind"] == "scene"


def test_add_beat_insert_after_renumbers_and_returns_sorted_list(docs_db):
    """add_beat(after_id=X) inserts right after X, renumbers everything, and
    returns the FULL order-sorted beats list (client replaces state wholesale)."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    a = cs.add_beat("p", "A")   # order 0
    b = cs.add_beat("p", "B")   # order 1
    c = cs.add_beat("p", "C")   # order 2

    result = cs.add_beat("p", "A2", kind="scene", after_id=a["id"])
    # returns the full list, order-sorted
    assert isinstance(result, list)
    titles = [x["title"] for x in result]
    assert titles == ["A", "A2", "B", "C"]
    assert [x["order"] for x in result] == [0, 1, 2, 3]
    inserted = next(x for x in result if x["title"] == "A2")
    assert inserted["kind"] == "scene"
    # tail entries shifted up; ids preserved
    assert {x["id"] for x in result} == {a["id"], b["id"], c["id"], inserted["id"]}


def test_add_beat_insert_after_last_appends_and_recontiguifies(docs_db):
    """Insert after the LAST beat lands at the end; a non-contiguous seed order is
    healed to 0..n by the renumber."""
    from app.services import concept_service as cs

    concept = cs.get_or_create_concept("p")
    docs_db.documents.update_one(   # non-contiguous seed orders [0, 5, 9]
        {"_id": concept["_id"]},
        {"$set": {"beats": [
            {"id": "b0", "title": "A", "summary": "", "status": "idea",
             "order": 0, "kind": "beat", "expanded_job_ids": []},
            {"id": "b5", "title": "B", "summary": "", "status": "idea",
             "order": 5, "kind": "beat", "expanded_job_ids": []},
            {"id": "b9", "title": "C", "summary": "", "status": "idea",
             "order": 9, "kind": "beat", "expanded_job_ids": []},
        ]}},
    )
    result = cs.add_beat("p", "D", after_id="b9")   # after the last
    assert [x["title"] for x in result] == ["A", "B", "C", "D"]
    assert [x["order"] for x in result] == [0, 1, 2, 3]   # recontiguified


def test_add_beat_insert_after_unknown_anchor_returns_none(docs_db):
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    cs.add_beat("p", "A")
    assert cs.add_beat("p", "X", after_id="no-such-id") is None


def test_add_beat_insert_tiebreak_is_order_then_id(docs_db):
    """A crash between the insert's $push and its renumber can leave a transient
    duplicate `order`; the (order, id) tiebreak renders it deterministically and
    the insert heals the numbering. Seed a duplicate-order state and assert the
    insert's returned sequence is deterministic by (order, id)."""
    from app.services import concept_service as cs

    concept = cs.get_or_create_concept("p")
    # two beats sharing order=1, array not order-sorted; ids chosen so id-order
    # (b-b < b-c) differs from array order (b-c before b-b).
    docs_db.documents.update_one(
        {"_id": concept["_id"]},
        {"$set": {"beats": [
            {"id": "b-a", "title": "A", "summary": "", "status": "idea",
             "order": 0, "kind": "beat", "expanded_job_ids": []},
            {"id": "b-c", "title": "C", "summary": "", "status": "idea",
             "order": 1, "kind": "beat", "expanded_job_ids": []},
            {"id": "b-b", "title": "B", "summary": "", "status": "idea",
             "order": 1, "kind": "beat", "expanded_job_ids": []},
        ]}},
    )
    result = cs.add_beat("p", "D", after_id="b-a")
    # (order, id) sort of the seed is [b-a(0), b-b(1), b-c(1)]; insert D after
    # b-a → [b-a, D, b-b, b-c], renumbered 0..3.
    assert [x["id"] for x in result][:1] == ["b-a"]
    assert [x["title"] for x in result] == ["A", "D", "B", "C"]
    assert [x["order"] for x in result] == [0, 1, 2, 3]


def test_update_beat_accepts_kind_and_rejects_invalid(docs_db):
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    beat = cs.add_beat("p", "Beat")
    releveled = cs.update_beat("p", beat["id"], kind="scene")
    assert releveled["kind"] == "scene"
    with pytest.raises(ValueError):
        cs.update_beat("p", beat["id"], kind="act")   # not a valid level


def test_beat_write_does_not_stale_a_pending_concept_block_save(docs_db):
    """§3.4 token-decoupling: a beat write between a concept read and a block save
    must NOT bump `updated_at`, so the block save's CAS (expected_updated_at) still
    matches — a rail/outline edit can't 409 the concept editor's in-flight
    autosave. And the block save leaves the beat write intact (field-disjoint)."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc = cs.save_concept_blocks("p", [{"id": "w1", "text": "writer prose"}])
    token = doc["updated_at"]           # the concept editor's in-flight CAS token

    # outline edits land in the window between the read and the pending save
    beat = cs.add_beat("p", "a beat")
    cs.update_beat("p", beat["id"], status="drafted", kind="scene")

    # the block save with the PRE-beat token still succeeds (no StaleSaveError)
    saved = cs.save_concept_blocks(
        "p", [{"id": "w1", "text": "writer prose, edited"}],
        expected_updated_at=token,
    )
    assert saved["blocks"][0]["text"] == "writer prose, edited"

    # and the beat write survived the block save (blocks/beats are write-disjoint)
    beats = cs.get_concept("p")["beats"]
    assert len(beats) == 1
    assert beats[0]["status"] == "drafted" and beats[0]["kind"] == "scene"


def test_beat_writes_do_not_bump_updated_at(docs_db):
    """ALL beat writes — the 4 outline CRUD ops AND the job-thread
    append_expanded_job — leave `updated_at` untouched; it guards `blocks`, not
    `beats` (§3.4). append_expanded_job runs on the expand hot path, so its bump
    would 409 a concept-editor autosave / restore CAS once expand is wired."""
    from app.services import concept_service as cs

    cs.get_or_create_concept("p")
    doc = cs.save_concept_blocks("p", [{"id": "w1", "text": "x"}])
    token = doc["updated_at"]

    a = cs.add_beat("p", "A")
    b = cs.add_beat("p", "B")
    cs.update_beat("p", a["id"], title="A!")
    cs.reorder_beats("p", [b["id"], a["id"]])
    cs.append_expanded_job("p", b["id"], "expand-job-1")   # the expand finishing write
    cs.delete_beat("p", a["id"])

    assert cs.get_concept("p")["updated_at"] == token   # never bumped by beat writes
