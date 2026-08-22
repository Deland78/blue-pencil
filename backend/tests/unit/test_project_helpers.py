"""Tests for project helper utilities."""
import pytest
from unittest.mock import patch
from bson import ObjectId
from fastapi import HTTPException

from app.services.project_helpers import get_project_or_404, serialize_project


class TestGetProjectOr404:

    @patch("app.services.project_helpers.db")
    def test_returns_project_when_found(self, mock_db):
        oid = ObjectId()
        project = {"_id": oid, "owner_id": "user1", "title": "Test"}
        mock_db.db.projects.find_one.return_value = project

        result = get_project_or_404(str(oid), "user1")
        assert result["title"] == "Test"

    @patch("app.services.project_helpers.db")
    def test_raises_404_when_not_found(self, mock_db):
        mock_db.db.projects.find_one.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            get_project_or_404(str(ObjectId()), "user1")
        assert exc_info.value.status_code == 404

    @patch("app.services.project_helpers.db")
    def test_raises_400_for_invalid_id(self, mock_db):
        with pytest.raises(HTTPException) as exc_info:
            get_project_or_404("not-a-valid-id", "user1")
        assert exc_info.value.status_code == 400


class TestSerializeProject:

    def test_converts_objectid_to_string(self):
        oid = ObjectId()
        project = {"_id": oid, "title": "Test"}
        result = serialize_project(project)
        assert result["_id"] == str(oid)
        assert result["id"] == str(oid)

    def test_handles_already_string_id(self):
        project = {"_id": "already-string", "title": "Test"}
        result = serialize_project(project)
        assert result["_id"] == "already-string"
        assert result["id"] == "already-string"

    def test_ignores_retired_nested_arrays(self):
        # serialize_project no longer walks concepts/outlines/chapters (the
        # Project model dropped those arrays in GW3 B4); it must still return
        # the doc unharmed and only convert the top-level id.
        oid = ObjectId()
        concept_oid = ObjectId()
        project = {
            "_id": oid,
            "concepts": [{"_id": concept_oid, "content": "test"}],
        }
        result = serialize_project(project)
        assert result["id"] == str(oid)
        # nested ids are left untouched (no longer serialized)
        assert result["concepts"][0]["_id"] == concept_oid
