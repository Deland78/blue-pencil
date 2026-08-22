"""Tests for the story router.

The HTTP surface under ``/projects/{project_id}/story``: the concept document
(get-or-create + block autosave with the ``updated_at`` staleness token) and
beats CRUD (add / patch / reorder / delete).

TestClient + mongomock fixtures from conftest, local-profile mode.
"""

import pytest
from bson import ObjectId

from app.core.config import settings
from app.services import concept_service


@pytest.fixture()
def local_mode():
    original_mode = settings.LOCAL_MODE
    original_username = settings.LOCAL_USERNAME
    settings.LOCAL_MODE = True
    settings.LOCAL_USERNAME = "local"
    yield
    settings.LOCAL_MODE = original_mode
    settings.LOCAL_USERNAME = original_username



def _make_project(test_client, mock_db) -> str:
    test_client.get("/projects/")  # lazily creates the "local" user
    user = mock_db.users.find_one({"username": "local"})
    result = mock_db.projects.insert_one({
        "title": "T",
        "owner_id": str(user["_id"]),
        "genre": ["Science Fiction"],
        "target_audience": "General Audience",
        "description": "d",
        "deleted_at": None,
    })
    return str(result.inserted_id)


# ---------------------------------------------------------------------------
# Concept
# ---------------------------------------------------------------------------


def test_get_concept(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.get(f"/projects/{pid}/story/concept")
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "concept"
    assert body["blocks"] == []
    assert body["updated_at"]      # the staleness token is present


def test_save_concept_blocks(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    # read the current token, then save with it (the echo contract)
    token = test_client.get(f"/projects/{pid}/story/concept").json()["updated_at"]
    blocks = [{"id": "b1", "type": "paragraph", "text": "A first line.", "origin": "writer"}]
    resp = test_client.put(
        f"/projects/{pid}/story/concept/blocks",
        json={"blocks": blocks, "expected_updated_at": token},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [b["text"] for b in body["blocks"]] == ["A first line."]
    # the response carries the NEXT token, and it advanced
    assert body["updated_at"] and body["updated_at"] != token


def test_save_concept_blocks_stale_token_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.get(f"/projects/{pid}/story/concept")
    stale = "2000-01-01T00:00:00+00:00"
    resp = test_client.put(
        f"/projects/{pid}/story/concept/blocks",
        json={"blocks": [], "expected_updated_at": stale},
    )
    assert resp.status_code == 409
    assert "reload" in resp.json()["detail"].lower()


def test_save_concept_blocks_missing_token_422(test_client, local_mode, mock_db):
    """``expected_updated_at`` is REQUIRED — an unconditional save (no token)
    would bypass the staleness guard entirely and could silently delete a
    just-crystallized AI section. No client exists yet, so the bypass is
    closed at the schema."""
    pid = _make_project(test_client, mock_db)
    test_client.get(f"/projects/{pid}/story/concept")
    resp = test_client.put(
        f"/projects/{pid}/story/concept/blocks",
        json={"blocks": []},
    )
    assert resp.status_code == 422


def test_save_concept_blocks_token_round_trips(test_client, local_mode, mock_db):
    """The next token returned by one save is accepted by the following save —
    the client threads the token through consecutive autosaves unmodified."""
    pid = _make_project(test_client, mock_db)
    token = test_client.get(f"/projects/{pid}/story/concept").json()["updated_at"]
    first = test_client.put(
        f"/projects/{pid}/story/concept/blocks",
        json={"blocks": [{"id": "b1", "type": "paragraph", "text": "one", "origin": "writer"}],
              "expected_updated_at": token},
    )
    assert first.status_code == 200
    next_token = first.json()["updated_at"]

    second = test_client.put(
        f"/projects/{pid}/story/concept/blocks",
        json={"blocks": [{"id": "b1", "type": "paragraph", "text": "one two", "origin": "writer"}],
              "expected_updated_at": next_token},
    )
    assert second.status_code == 200
    assert [b["text"] for b in second.json()["blocks"]] == ["one two"]


# ---------------------------------------------------------------------------
# Outline (GW 3.8 — BlockNote free-form outliner, opaque block JSON)
# ---------------------------------------------------------------------------


def test_get_outline_empty_default(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    r = test_client.get(f"/projects/{pid}/story/outline")
    assert r.status_code == 200
    assert r.json() == {"blocks": []}


def test_put_then_get_outline(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    blocks = [{"id": "a1", "type": "outlineItem", "props": {"status": "new"},
               "content": [{"type": "text", "text": "A first line"}], "children": []}]
    r = test_client.put(f"/projects/{pid}/story/outline", json={"blocks": blocks})
    assert r.status_code == 200
    assert r.json() == {"blocks": blocks}
    r2 = test_client.get(f"/projects/{pid}/story/outline")
    assert r2.json() == {"blocks": blocks}


def test_put_outline_rejects_bad_shape(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    r = test_client.put(f"/projects/{pid}/story/outline", json={"blocks": "nope"})
    assert r.status_code == 422  # pydantic body validation (blocks must be List[dict])


def test_put_outline_oversize_is_sanitized_422(test_client, local_mode, mock_db):
    """A too-large payload drives the SERVICE's ValueError through the HTTP layer:
    the router maps it to 422 and NEVER leaks the raw message (kill-list), the same
    contract as concept-block saves."""
    pid = _make_project(test_client, mock_db)
    huge = [{"id": "b", "type": "outlineItem", "props": {},
             "content": [{"type": "text", "text": "x" * 2_000_000}], "children": []}]
    r = test_client.put(f"/projects/{pid}/story/outline", json={"blocks": huge})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "too large" not in detail            # raw service message is not leaked
    assert "valid shape" in detail              # the friendly, fixed copy


def test_save_concept_blocks_value_error_is_sanitized(test_client, local_mode, mock_db, monkeypatch):
    """Kill-list (GW3.1 #4): a ValueError from the concept save (e.g. a bad block
    shape) must NOT leak raw internals to the UI — no pydantic dump, no
    'app.models' path, no 'plan §' text, no 'Block.text' invariant string. It
    surfaces a friendly 422."""
    pid = _make_project(test_client, mock_db)
    token = test_client.get(f"/projects/{pid}/story/concept").json()["updated_at"]

    def boom(*a, **k):
        raise ValueError(
            "invalid block shape: 1 validation error for Block\n"
            "Block.text may not contain '\\n' (plan §6): app.models.story.split_paragraphs"
        )

    monkeypatch.setattr(concept_service, "save_concept_blocks", boom)
    resp = test_client.put(
        f"/projects/{pid}/story/concept/blocks",
        json={"blocks": [], "expected_updated_at": token},
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert "app.models" not in detail
    assert "plan §" not in detail
    assert "Block.text" not in detail
    assert "validation error" not in detail


# ---------------------------------------------------------------------------
# Beats CRUD
# ---------------------------------------------------------------------------


def test_beats_crud(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)

    # add two beats
    a = test_client.post(f"/projects/{pid}/story/beats",
                         json={"title": "Setup", "summary": "the world"}).json()
    b = test_client.post(f"/projects/{pid}/story/beats",
                         json={"title": "Turn"}).json()
    assert a["order"] == 0 and b["order"] == 1
    assert a["status"] == "idea"

    # patch one
    patched = test_client.patch(f"/projects/{pid}/story/beats/{a['id']}",
                                json={"title": "Cold open", "status": "drafted"})
    assert patched.status_code == 200
    assert patched.json()["title"] == "Cold open"
    assert patched.json()["status"] == "drafted"

    # reorder
    ro = test_client.post(f"/projects/{pid}/story/beats/reorder",
                          json={"ordered_ids": [b["id"], a["id"]]})
    assert ro.status_code == 200
    assert [x["id"] for x in ro.json()] == [b["id"], a["id"]]

    # delete
    d = test_client.delete(f"/projects/{pid}/story/beats/{a['id']}")
    assert d.status_code == 200
    remaining = concept_service.get_concept(pid)["beats"]
    assert [x["id"] for x in remaining] == [b["id"]]


def test_beats_reorder_mismatch_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = test_client.post(f"/projects/{pid}/story/beats", json={"title": "A"}).json()
    resp = test_client.post(f"/projects/{pid}/story/beats/reorder",
                            json={"ordered_ids": [a["id"], "ghost"]})
    assert resp.status_code == 409


def test_unknown_beat_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    concept_service.get_or_create_concept(pid)
    assert test_client.patch(f"/projects/{pid}/story/beats/nope",
                             json={"title": "x"}).status_code == 404
    assert test_client.delete(f"/projects/{pid}/story/beats/nope").status_code == 404


def test_beat_insert_after_and_kind(test_client, local_mode, mock_db):
    """POST /beats with after_id inserts between and returns the full sorted list;
    kind rides add + patch (Outline, GW3.5 A1)."""
    pid = _make_project(test_client, mock_db)
    a = test_client.post(f"/projects/{pid}/story/beats",
                         json={"title": "A", "kind": "scene"}).json()
    b = test_client.post(f"/projects/{pid}/story/beats", json={"title": "B"}).json()
    assert a["kind"] == "scene" and b["kind"] == "beat"

    resp = test_client.post(f"/projects/{pid}/story/beats",
                            json={"title": "A2", "after_id": a["id"]})
    assert resp.status_code == 200
    body = resp.json()
    assert [x["title"] for x in body] == ["A", "A2", "B"]

    # re-level via patch
    patched = test_client.patch(f"/projects/{pid}/story/beats/{b['id']}",
                                json={"kind": "scene"})
    assert patched.status_code == 200 and patched.json()["kind"] == "scene"


def test_beat_insert_after_unknown_anchor_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/story/beats",
                            json={"title": "X", "after_id": "ghost"})
    assert resp.status_code == 404


def test_unknown_project_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())
    assert test_client.get(f"/projects/{missing}/story/concept").status_code == 404
