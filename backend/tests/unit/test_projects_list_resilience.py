"""GET /projects must not 500/400 because a single legacy doc is malformed.

Regression for the Phase-6 evidence finding: one project with a bad-shaped
field made ``Project(**p)`` raise ValidationError in the list loop, which the
``@handle_endpoint_errors`` decorator re-raised as a 400 carrying the RAW
Pydantic message — one bad doc broke the whole Library list AND leaked the raw
error. The list must skip-and-log the unparseable doc and still return the rest.

Since GW3 B4 retired the long-form story types, a legacy doc carrying
``story_type: "novel"`` is now itself unparseable (novel is no longer a valid
enum value) — the realistic post-B4 malformation this regression guards.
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
    # Touch the list once so LOCAL_MODE creates the implicit local user.
    test_client.get("/projects/")
    user = mock_db.users.find_one({"username": "local"})
    return str(user["_id"])


def test_list_skips_unparseable_project(test_client, mock_db, local_mode):
    oid = _owner_id(test_client, mock_db)
    mock_db.projects.insert_one({
        "title": "Good One", "owner_id": oid, "genre": ["Fiction"],
        "target_audience": "adult", "description": "d", "deleted_at": None,
    })
    # Malformed legacy shape: story_type "novel" is a retired enum value.
    mock_db.projects.insert_one({
        "title": "Bad Legacy", "owner_id": oid, "genre": ["Fiction"],
        "target_audience": "adult", "description": "d", "deleted_at": None,
        "story_type": "novel",
    })

    resp = test_client.get("/projects/")

    assert resp.status_code == 200
    titles = [p["title"] for p in resp.json()]
    assert "Good One" in titles          # the valid project still lists
    assert "Bad Legacy" not in titles    # the unparseable one is skipped, not fatal


def test_get_project_on_unparseable_legacy_doc_is_404_not_500(test_client, mock_db, local_mode):
    """GET /projects/{id} on a legacy doc whose story_type is a retired enum
    ('novel') must treat it as unavailable (404) — never a 500/400 that leaks a
    raw Pydantic ValidationError. Mirrors list_projects' skip-and-log: the doc
    can't be represented as a Project, so by id it reads as not found."""
    oid = _owner_id(test_client, mock_db)
    result = mock_db.projects.insert_one({
        "title": "Bad Legacy", "owner_id": oid, "genre": ["Fiction"],
        "target_audience": "adult", "description": "d", "deleted_at": None,
        "story_type": "novel",
    })

    resp = test_client.get(f"/projects/{result.inserted_id}")

    assert resp.status_code == 404
    # And the response carries a human detail, never the raw Pydantic error text.
    assert "novel" not in (resp.json().get("detail") or "").lower()


def test_list_ok_when_all_projects_valid(test_client, mock_db, local_mode):
    oid = _owner_id(test_client, mock_db)
    mock_db.projects.insert_one({
        "title": "Alpha", "owner_id": oid, "genre": ["Fiction"],
        "target_audience": "adult", "description": "d", "deleted_at": None,
    })
    resp = test_client.get("/projects/")
    assert resp.status_code == 200
    assert [p["title"] for p in resp.json()] == ["Alpha"]
