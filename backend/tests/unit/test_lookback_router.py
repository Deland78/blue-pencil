# backend/tests/unit/test_lookback_router.py
import pytest
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone
from fastapi.testclient import TestClient
from bson import ObjectId

from app.main import app
from app.models.lookback_miss import MissCategory
from app.routers.auth import get_current_user

_SVC = "app.routers.lookback"


@pytest.fixture
def mock_user():
    return MagicMock(id="user123", username="testuser")


@pytest.fixture
def client(mock_user):
    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides = {}


# ---------------------------------------------------------------------------
# POST /misses
# ---------------------------------------------------------------------------


class TestCreateMiss:
    @patch(f"{_SVC}.record_miss")
    @patch(f"{_SVC}.db")
    def test_create_miss(self, mock_db, mock_record, client):
        miss_id = str(ObjectId())
        mock_record.return_value = {
            "_id": miss_id,
            "project_id": "proj123",
            "chapter_number": 3,
            "error_description": "Eye color changed.",
            "what_was_missed": "Blue eyes in ch1.",
            "what_should_have_been_caught": "Check entity registry.",
            "category": "entity_error",
            "reflected": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        resp = client.post(
            "/lookback/misses",
            json={
                "project_id": "proj123",
                "chapter_number": 3,
                "error_description": "Eye color changed.",
                "what_was_missed": "Blue eyes in ch1.",
                "what_should_have_been_caught": "Check entity registry.",
                "category": "entity_error",
            },
        )
        assert resp.status_code == 201
        assert resp.json()["_id"] == miss_id
        mock_record.assert_called_once()

    @patch(f"{_SVC}.record_miss")
    @patch(f"{_SVC}.db")
    def test_create_miss_validation_error(self, mock_db, mock_record, client):
        resp = client.post(
            "/lookback/misses",
            json={
                "project_id": "",
                "chapter_number": 0,
                "error_description": "",
                "what_was_missed": "",
                "what_should_have_been_caught": "",
                "category": "entity_error",
            },
        )
        assert resp.status_code == 422

    @patch(f"{_SVC}.record_miss")
    @patch(f"{_SVC}.db")
    def test_create_miss_invalid_category(self, mock_db, mock_record, client):
        resp = client.post(
            "/lookback/misses",
            json={
                "project_id": "proj123",
                "chapter_number": 3,
                "error_description": "Error.",
                "what_was_missed": "Something.",
                "what_should_have_been_caught": "Something else.",
                "category": "nonexistent_category",
            },
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /misses
# ---------------------------------------------------------------------------


class TestListMisses:
    @patch(f"{_SVC}.get_misses")
    @patch(f"{_SVC}.db")
    def test_list_misses_no_filters(self, mock_db, mock_get, client):
        mock_get.return_value = []

        resp = client.get("/lookback/misses")
        assert resp.status_code == 200
        assert resp.json() == []
        mock_get.assert_called_once()

    @patch(f"{_SVC}.get_misses")
    @patch(f"{_SVC}.db")
    def test_list_misses_with_filters(self, mock_db, mock_get, client):
        mock_get.return_value = []

        resp = client.get(
            "/lookback/misses?project_id=proj123&reflected=false&category=entity_error&limit=50&offset=10"
        )
        assert resp.status_code == 200
        mock_get.assert_called_once_with(
            project_id="proj123",
            reflected=False,
            category=MissCategory.ENTITY_ERROR,
            limit=50,
            offset=10,
        )

    @patch(f"{_SVC}.get_misses")
    @patch(f"{_SVC}.db")
    def test_list_misses_returns_data(self, mock_db, mock_get, client):
        miss_id = str(ObjectId())
        mock_get.return_value = [
            {
                "_id": miss_id,
                "project_id": "proj123",
                "chapter_number": 3,
                "error_description": "Eye color changed.",
                "what_was_missed": "Blue eyes.",
                "what_should_have_been_caught": "Check registry.",
                "category": "entity_error",
                "reflected": False,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        ]

        resp = client.get("/lookback/misses")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["_id"] == miss_id
