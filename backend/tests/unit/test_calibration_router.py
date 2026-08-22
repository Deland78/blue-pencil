# backend/tests/unit/test_calibration_router.py
import pytest
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone
from fastapi.testclient import TestClient
from bson import ObjectId

from app.main import app
from app.routers.auth import get_current_user

_SVC = "app.routers.calibration"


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


class TestCalibrationExampleEndpoints:
    @patch(f"{_SVC}.create_calibration_example")
    @patch(f"{_SVC}.db")
    def test_create_example(self, mock_db, mock_create, client):
        example_id = str(ObjectId())
        mock_create.return_value = {
            "_id": example_id,
            "passage": "A test passage with enough words to satisfy validation requirements.",
            "dimension": "craft",
            "score": 7.0,
            "annotation": "Good craft.",
            "provenance": {"source_type": "user_scored", "source_name": "Test"},
            "genre": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "embedding_id": None,
        }

        resp = client.post(
            "/calibration/examples",
            json={
                "passage": "A test passage with enough words to satisfy validation requirements.",
                "dimension": "craft",
                "score": 7.0,
                "annotation": "Good craft.",
                "provenance": {"source_type": "user_scored", "source_name": "Test"},
            },
        )
        assert resp.status_code == 201
        assert resp.json()["score"] == 7.0

    @patch(f"{_SVC}.list_calibration_examples")
    @patch(f"{_SVC}.db")
    def test_list_examples_with_filters(self, mock_db, mock_list, client):
        mock_list.return_value = []

        resp = client.get("/calibration/examples?dimension=craft&score_min=7")
        assert resp.status_code == 200
        mock_list.assert_called_once()

    @patch(f"{_SVC}.get_calibration_example")
    @patch(f"{_SVC}.db")
    def test_get_example(self, mock_db, mock_get, client):
        example_id = str(ObjectId())
        mock_get.return_value = {
            "_id": example_id,
            "passage": "Some passage with ten words to satisfy minimum easily enough.",
            "dimension": "craft",
            "score": 7.0,
            "annotation": "Good.",
            "provenance": {"source_type": "user_scored", "source_name": "Test"},
            "genre": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "embedding_id": None,
        }

        resp = client.get(f"/calibration/examples/{example_id}")
        assert resp.status_code == 200
        assert resp.json()["_id"] == example_id

    @patch(f"{_SVC}.get_calibration_example")
    @patch(f"{_SVC}.db")
    def test_get_example_not_found(self, mock_db, mock_get, client):
        mock_get.return_value = None

        resp = client.get(f"/calibration/examples/{str(ObjectId())}")
        assert resp.status_code == 404

    @patch(f"{_SVC}.update_calibration_example")
    @patch(f"{_SVC}.db")
    def test_update_example(self, mock_db, mock_update, client):
        example_id = str(ObjectId())
        mock_update.return_value = {
            "_id": example_id,
            "passage": "Updated passage with enough words to satisfy minimum.",
            "dimension": "craft",
            "score": 9.0,
            "annotation": "Excellent.",
            "provenance": {"source_type": "user_scored", "source_name": "Test"},
            "genre": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "embedding_id": None,
        }

        resp = client.patch(
            f"/calibration/examples/{example_id}",
            json={"score": 9.0},
        )
        assert resp.status_code == 200
        assert resp.json()["score"] == 9.0

    @patch(f"{_SVC}.update_calibration_example")
    @patch(f"{_SVC}.db")
    def test_update_example_not_found(self, mock_db, mock_update, client):
        mock_update.return_value = None

        resp = client.patch(
            f"/calibration/examples/{str(ObjectId())}",
            json={"score": 9.0},
        )
        assert resp.status_code == 404

    @patch(f"{_SVC}.delete_calibration_example")
    @patch(f"{_SVC}.db")
    def test_delete_example(self, mock_db, mock_delete, client):
        mock_delete.return_value = True

        resp = client.delete(f"/calibration/examples/{str(ObjectId())}")
        assert resp.status_code == 204

    @patch(f"{_SVC}.delete_calibration_example")
    @patch(f"{_SVC}.db")
    def test_delete_example_not_found(self, mock_db, mock_delete, client):
        mock_delete.return_value = False

        resp = client.delete(f"/calibration/examples/{str(ObjectId())}")
        assert resp.status_code == 404


class TestEditorialRuleEndpoints:
    @patch(f"{_SVC}.create_editorial_rule")
    @patch(f"{_SVC}.db")
    def test_create_rule(self, mock_db, mock_create, client):
        rule_id = str(ObjectId())
        mock_create.return_value = {
            "_id": rule_id,
            "rule": "Drop 2 points for unearned revelations.",
            "dimension": "structure_tension",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [],
            "active": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "embedding_id": None,
        }

        resp = client.post(
            "/calibration/rules",
            json={
                "rule": "Drop 2 points for unearned revelations.",
                "dimension": "structure_tension",
                "rule_type": "deduction",
                "penalty_points": 2.0,
                "scope": {"level": "universal"},
            },
        )
        assert resp.status_code == 201
        assert resp.json()["rule_type"] == "deduction"

    @patch(f"{_SVC}.list_editorial_rules")
    @patch(f"{_SVC}.db")
    def test_list_rules(self, mock_db, mock_list, client):
        mock_list.return_value = []

        resp = client.get("/calibration/rules?dimension=craft&active_only=true")
        assert resp.status_code == 200
        mock_list.assert_called_once()

    @patch(f"{_SVC}.get_editorial_rule")
    @patch(f"{_SVC}.db")
    def test_get_rule(self, mock_db, mock_get, client):
        rule_id = str(ObjectId())
        mock_get.return_value = {
            "_id": rule_id,
            "rule": "Drop 2 points for unearned revelations.",
            "dimension": "structure_tension",
            "rule_type": "deduction",
            "penalty_points": 2.0,
            "scope": {"level": "universal"},
            "examples": [],
            "active": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "embedding_id": None,
        }

        resp = client.get(f"/calibration/rules/{rule_id}")
        assert resp.status_code == 200
        assert resp.json()["_id"] == rule_id

    @patch(f"{_SVC}.get_editorial_rule")
    @patch(f"{_SVC}.db")
    def test_get_rule_not_found(self, mock_db, mock_get, client):
        mock_get.return_value = None

        resp = client.get(f"/calibration/rules/{str(ObjectId())}")
        assert resp.status_code == 404

    @patch(f"{_SVC}.update_editorial_rule")
    @patch(f"{_SVC}.db")
    def test_update_rule(self, mock_db, mock_update, client):
        rule_id = str(ObjectId())
        mock_update.return_value = {
            "_id": rule_id,
            "rule": "Updated rule text.",
            "dimension": "structure_tension",
            "rule_type": "deduction",
            "penalty_points": 3.0,
            "scope": {"level": "universal"},
            "examples": [],
            "active": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "embedding_id": None,
        }

        resp = client.patch(
            f"/calibration/rules/{rule_id}",
            json={"penalty_points": 3.0},
        )
        assert resp.status_code == 200
        assert resp.json()["penalty_points"] == 3.0

    @patch(f"{_SVC}.update_editorial_rule")
    @patch(f"{_SVC}.db")
    def test_update_rule_not_found(self, mock_db, mock_update, client):
        mock_update.return_value = None

        resp = client.patch(
            f"/calibration/rules/{str(ObjectId())}",
            json={"penalty_points": 3.0},
        )
        assert resp.status_code == 404

    @patch(f"{_SVC}.delete_editorial_rule")
    @patch(f"{_SVC}.db")
    def test_delete_rule(self, mock_db, mock_delete, client):
        mock_delete.return_value = True

        resp = client.delete(f"/calibration/rules/{str(ObjectId())}")
        assert resp.status_code == 204

    @patch(f"{_SVC}.delete_editorial_rule")
    @patch(f"{_SVC}.db")
    def test_delete_rule_not_found(self, mock_db, mock_delete, client):
        mock_delete.return_value = False

        resp = client.delete(f"/calibration/rules/{str(ObjectId())}")
        assert resp.status_code == 404
