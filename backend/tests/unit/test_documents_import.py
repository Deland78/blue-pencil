"""GW 3.7 PR2 — per-story import (`POST /documents/import`), spec §6.4/§6.6.

Import matches by project ``_id`` and lands the incoming manuscript
NON-DESTRUCTIVELY as a new ``DocVersion(kind=import)`` — the live head is never
overwritten. One test per branch: version_added / no_change / bootstrap /
story_created / validation-422 / legacy-origin coercion / round-trip fidelity.
Adds NO AI call and NO ledger entry.
"""

import pytest
from bson import ObjectId

from app.core.config import settings


@pytest.fixture()
def local_mode():
    original_mode = settings.LOCAL_MODE
    original_username = settings.LOCAL_USERNAME
    settings.LOCAL_MODE = True
    settings.LOCAL_USERNAME = "local"
    yield
    settings.LOCAL_MODE = original_mode
    settings.LOCAL_USERNAME = original_username


def _make_project(test_client, mock_db, title="My Story") -> str:
    test_client.get("/projects/")  # lazily creates the "local" user
    user = mock_db.users.find_one({"username": "local"})
    result = mock_db.projects.insert_one({
        "title": title,
        "owner_id": str(user["_id"]),
        "genre": ["Science Fiction"],
        "target_audience": "General Audience",
        "description": "d",
        "deleted_at": None,
    })
    return str(result.inserted_id)


def _gwstory(project_id: str, blocks, title="My Story", label="Alex") -> dict:
    return {
        "format": "gwstory",
        "format_version": 1,
        "exported_at": "2026-07-26T00:00:00Z",
        "source_label": label,
        "project": {"id": project_id, "title": title},
        "manuscript": {"kind": "manuscript", "blocks": blocks,
                       "word_count": sum(len(b.get("text", "").split()) for b in blocks)},
    }


# --- branch 1: existing project + manuscript, incoming ≠ head ----------------

def test_import_existing_project_adds_version_head_unchanged(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "the local draft"}]})

    payload = _gwstory(pid, [{"text": "an imported, different draft"}], label="Alex")
    resp = test_client.post("/documents/import", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["action"] == "version_added"
    assert body["version_number"] >= 1

    # Head is UNTOUCHED — the recipient's live draft survives.
    head = test_client.get(f"/projects/{pid}/manuscript").json()
    assert [b["text"] for b in head["blocks"]] == ["the local draft"]

    # A kind=import version named "Imported from {label} — {date}" now exists.
    versions = test_client.get(f"/projects/{pid}/docs/manuscript/versions").json()
    imp = [v for v in versions if v["kind"] == "import"]
    assert len(imp) == 1
    assert imp[0]["name"].startswith("Imported from Alex — ")
    full = test_client.get(f"/projects/{pid}/docs/manuscript/versions/{imp[0]['number']}").json()
    assert [b["text"] for b in full["blocks"]] == ["an imported, different draft"]


# --- branch 2: incoming == current head → no_change --------------------------

def test_import_no_change_on_identical_head(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "same words here"}]})
    head = test_client.get(f"/projects/{pid}/manuscript").json()

    # Feed back the EXACT stored head blocks (what an export→re-import produces).
    payload = _gwstory(pid, head["blocks"])
    resp = test_client.post("/documents/import", json=payload)
    assert resp.status_code == 200
    assert resp.json()["action"] == "no_change"

    # No import version was written.
    versions = test_client.get(f"/projects/{pid}/docs/manuscript/versions").json()
    assert not any(v["kind"] == "import" for v in versions)


# --- branch 3: existing project, NO manuscript doc yet -----------------------

def test_import_existing_project_no_manuscript_creates_doc(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)  # never touched its manuscript
    assert mock_db.documents.count_documents({"project_id": pid}) == 0

    payload = _gwstory(pid, [{"text": "landed as the first head"}])
    resp = test_client.post("/documents/import", json=payload)
    assert resp.status_code == 200
    assert resp.json()["action"] == "version_added"

    head = test_client.get(f"/projects/{pid}/manuscript").json()
    assert [b["text"] for b in head["blocks"]] == ["landed as the first head"]
    versions = test_client.get(f"/projects/{pid}/docs/manuscript/versions").json()
    assert any(v["kind"] == "import" for v in versions)


# --- branch 4: unknown _id → create the story --------------------------------

def test_import_unknown_id_creates_story(test_client, local_mode, mock_db):
    unknown = str(ObjectId())
    assert mock_db.projects.count_documents({"_id": ObjectId(unknown)}) == 0

    payload = _gwstory(unknown, [{"text": "a brand new story"}], title="Fresh Import")
    resp = test_client.post("/documents/import", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["action"] == "story_created"
    # Identity preserved: the new project carries the FILE's _id.
    assert body["project_id"] == unknown
    assert mock_db.projects.count_documents({"_id": ObjectId(unknown)}) == 1
    proj = mock_db.projects.find_one({"_id": ObjectId(unknown)})
    assert proj["title"] == "Fresh Import"

    head = test_client.get(f"/projects/{unknown}/manuscript").json()
    assert [b["text"] for b in head["blocks"]] == ["a brand new story"]


# --- branch 5: validation → 422, no partial write ----------------------------

def test_import_bad_format_422(test_client, local_mode, mock_db):
    payload = _gwstory(str(ObjectId()), [{"text": "x"}])
    payload["format"] = "not-gwstory"
    assert test_client.post("/documents/import", json=payload).status_code == 422


def test_import_bad_format_version_422(test_client, local_mode, mock_db):
    payload = _gwstory(str(ObjectId()), [{"text": "x"}])
    payload["format_version"] = 2
    assert test_client.post("/documents/import", json=payload).status_code == 422


def test_import_too_many_blocks_422_no_write(test_client, local_mode, mock_db):
    unknown = str(ObjectId())
    payload = _gwstory(unknown, [{"text": "x"} for _ in range(20_001)])
    resp = test_client.post("/documents/import", json=payload)
    assert resp.status_code == 422
    # No partial write: neither the project nor any document/version was created.
    assert mock_db.projects.count_documents({"_id": ObjectId(unknown)}) == 0
    assert mock_db.documents.count_documents({}) == 0
    assert mock_db.doc_versions.count_documents({}) == 0


# --- branch 6: legacy origin="ai" coerces to ai_draft ------------------------

def test_import_legacy_origin_ai_coerces(test_client, local_mode, mock_db):
    unknown = str(ObjectId())
    payload = _gwstory(unknown, [{"id": "b1", "type": "paragraph",
                                  "origin": "ai", "text": "legacy tinted line"}])
    resp = test_client.post("/documents/import", json=payload)
    assert resp.status_code == 200

    head = test_client.get(f"/projects/{unknown}/manuscript").json()
    assert head["blocks"][0]["origin"] == "ai_draft"


# --- branch 7: round-trip fidelity (export → import on an empty DB) -----------

def test_round_trip_fidelity(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db, title="Round Trip")
    test_client.put(
        f"/projects/{pid}/manuscript",
        json={"blocks": [{"text": "chapter one"}, {"text": "chapter two"}]},
    )
    exported = test_client.get(f"/documents/{pid}/export").json()

    # Simulate a fresh machine: wipe every story artifact, keep the local user.
    mock_db.projects.delete_many({})
    mock_db.documents.delete_many({})
    mock_db.doc_versions.delete_many({})

    resp = test_client.post("/documents/import", json=exported)
    assert resp.status_code == 200
    assert resp.json()["action"] == "story_created"

    head = test_client.get(f"/projects/{pid}/manuscript").json()
    assert head["blocks"] == exported["manuscript"]["blocks"]  # exact fidelity


def test_import_adds_no_ledger_entry(test_client, local_mode, mock_db):
    """Spec §6.6 #8: import makes no AI call — nothing new lands in the ledger."""
    before = mock_db.ledger.count_documents({})
    payload = _gwstory(str(ObjectId()), [{"text": "no ai here"}])
    test_client.post("/documents/import", json=payload)
    assert mock_db.ledger.count_documents({}) == before
