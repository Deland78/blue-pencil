"""Tests for local-profile mode (Phase 0 / GW3 P6 B5): a single implicit local
user, no JWT login. LOCAL_MODE is now the only mode — the JWT flow is gone."""

import pytest

from app.core.config import settings


@pytest.fixture()
def local_mode():
    original_mode = settings.LOCAL_MODE
    original_username = settings.LOCAL_USERNAME
    settings.LOCAL_MODE = True
    settings.LOCAL_USERNAME = "local"  # pin: the developer .env may override this
    yield
    settings.LOCAL_MODE = original_mode
    settings.LOCAL_USERNAME = original_username


class TestLocalMode:
    def test_projects_accessible_without_auth_header(self, test_client, local_mode):
        resp = test_client.get("/projects/")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_local_user_created_once(self, test_client, local_mode, mock_db):
        test_client.get("/projects/")
        test_client.get("/projects/")
        assert mock_db.users.count_documents({"username": "local"}) == 1

    def test_created_project_belongs_to_local_user(self, test_client, local_mode, mock_db):
        resp = test_client.post("/projects/", json={
            "title": "Local Story",
            "genre": ["Science Fiction"],
            "target_audience": "General Audience",
            "description": "A story",
            "story_type": "short_story",
            "total_word_count_min": 1000,
            "total_word_count_max": 15000,
        })
        assert resp.status_code in (200, 201)
        local_user = mock_db.users.find_one({"username": "local"})
        listed = test_client.get("/projects/").json()
        assert len(listed) == 1
        assert listed[0]["title"] == "Local Story"
        project = mock_db.projects.find_one({})
        assert project["owner_id"] == str(local_user["_id"])


class TestConfigurableLocalUsername:
    def test_local_mode_can_adopt_existing_account(self, test_client, local_mode, mock_db):
        """LOCAL_USERNAME lets local mode resolve to an existing user (so a
        writer keeps their existing projects without any data migration)."""
        existing = mock_db.users.insert_one({
            "username": "existing_writer", "email": "writer@example.com",
            "hashed_password": "x", "is_active": True,
        })
        mock_db.projects.insert_one({
            "title": "Existing Story", "owner_id": str(existing.inserted_id),
            "genre": ["SF"], "target_audience": "General", "description": "d",
            "deleted_at": None,
        })
        original = settings.LOCAL_USERNAME
        settings.LOCAL_USERNAME = "existing_writer"
        try:
            listed = test_client.get("/projects/").json()
            assert [p["title"] for p in listed] == ["Existing Story"]
            assert mock_db.users.count_documents({}) == 1  # no new user created
        finally:
            settings.LOCAL_USERNAME = original


class TestJwtEndpointsRemoved:
    """B5 guard: the JWT auth endpoints are gone, scoped requests need no header,
    and get_current_user is a callable-without-args sync dependency."""

    @pytest.mark.parametrize("path", ["/auth/token", "/auth/register", "/auth/refresh"])
    def test_removed_auth_endpoints_404(self, test_client, path):
        resp = test_client.post(path, json={})
        assert resp.status_code == 404

    def test_scoped_request_works_without_auth_header(self, test_client, local_mode, mock_db):
        from bson import ObjectId

        # Create + get a project round-trips, owner-scoped to the local user,
        # with NO Authorization header anywhere.
        create = test_client.post("/projects/", json={
            "title": "No-Auth Story",
            "genre": ["Science Fiction"],
            "target_audience": "General Audience",
            "description": "A story",
            "story_type": "short_story",
            "total_word_count_min": 1000,
            "total_word_count_max": 15000,
        })
        assert create.status_code in (200, 201)
        project_id = create.json().get("id") or create.json().get("_id")

        got = test_client.get(f"/projects/{project_id}")
        assert got.status_code == 200
        assert got.json()["title"] == "No-Auth Story"

        local_user = mock_db.users.find_one({"username": "local"})
        project = mock_db.projects.find_one({"_id": ObjectId(project_id)})
        assert project["owner_id"] == str(local_user["_id"])

    def test_get_current_user_is_sync_and_returns_local_user(self, test_client, local_mode, mock_db):
        import inspect

        from app.models.user import User
        from app.routers.auth import get_current_user

        assert not inspect.iscoroutinefunction(get_current_user)
        user = get_current_user()  # called directly, no args
        assert isinstance(user, User)
        assert user.username == "local"
        local_user = mock_db.users.find_one({"username": "local"})
        assert user.id == str(local_user["_id"])
