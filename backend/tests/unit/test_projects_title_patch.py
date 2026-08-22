"""GW 3.8 PR2 — PATCH /projects/{id} narrow title rename.

The existing PUT /projects/{id} demands a full ProjectCreate body (title + genre +
audience + description + story_type) and runs the story-type immutability guard —
too heavy for a rename. This narrow PATCH updates ONLY the title, owner-scoped.
"""
import pytest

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


def _owner_id(test_client, mock_db) -> str:
    test_client.get("/projects/")
    user = mock_db.users.find_one({"username": "local"})
    return str(user["_id"])


def _make_project(mock_db, oid, title="Old Title", story_type="short_story") -> str:
    r = mock_db.projects.insert_one({
        "title": title, "owner_id": oid, "genre": ["Fiction"],
        "target_audience": "adult", "description": "d", "story_type": story_type,
        "deleted_at": None,
    })
    return str(r.inserted_id)


def test_patch_title_updates_only_the_title(test_client, mock_db, local_mode):
    oid = _owner_id(test_client, mock_db)
    pid = _make_project(mock_db, oid, title="Old Title", story_type="flash_fiction")

    r = test_client.patch(f"/projects/{pid}", json={"title": "A Sharper Name"})
    assert r.status_code == 200
    assert r.json()["title"] == "A Sharper Name"

    stored = mock_db.projects.find_one({"_id": __import__("bson").ObjectId(pid)})
    assert stored["title"] == "A Sharper Name"
    assert stored["story_type"] == "flash_fiction"   # immutable field untouched


def test_patch_title_trims_and_rejects_blank(test_client, mock_db, local_mode):
    oid = _owner_id(test_client, mock_db)
    pid = _make_project(mock_db, oid)

    assert test_client.patch(f"/projects/{pid}", json={"title": "   "}).status_code == 422
    assert test_client.patch(f"/projects/{pid}", json={"title": ""}).status_code == 422


def test_patch_title_unknown_project_404(test_client, mock_db, local_mode):
    _owner_id(test_client, mock_db)
    missing = "6123456789abcdef01234567"
    assert test_client.patch(f"/projects/{missing}", json={"title": "X"}).status_code == 404


def test_patch_title_not_owner_404(test_client, mock_db, local_mode):
    _owner_id(test_client, mock_db)
    # a project owned by someone else must be invisible (404, not 403).
    other = _make_project(mock_db, "someone-else-oid", title="Theirs")
    assert test_client.patch(f"/projects/{other}", json={"title": "Mine now"}).status_code == 404
