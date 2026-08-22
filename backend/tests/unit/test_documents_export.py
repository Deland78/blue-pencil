"""GW 3.7 PR2 — per-story export (`GET /documents/{project_id}/export`).

The export is read-only: it returns the `.gwstory` JSON envelope (spec §6.2/§6.3)
with a `Content-Disposition: attachment` header, and 404s when the project or its
manuscript is absent. No AI, no ledger, no version write, no `kind` param.
"""

import json

import pytest
from bson import ObjectId

from app.core.config import settings
from app.services import document_service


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
    """Create a project owned by the implicit local user; return its id string."""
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


def test_export_returns_gwstory_payload(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db, title="Sample Story")
    test_client.put(
        f"/projects/{pid}/manuscript",
        json={"blocks": [{"text": "one two three"}, {"text": "four five"}]},
    )

    resp = test_client.get(f"/documents/{pid}/export")
    assert resp.status_code == 200

    # attachment header, filename slug + .gwstory extension
    disp = resp.headers["content-disposition"]
    assert disp.startswith("attachment;")
    assert ".gwstory" in disp
    assert "sample-story" in disp

    body = resp.json()
    assert body["format"] == "gwstory"
    assert body["format_version"] == 1
    assert body["exported_at"]                       # present (spec §6.2)
    assert body["source_label"]                      # present (names the import version)
    assert body["project"]["id"] == pid
    assert body["project"]["title"] == "Sample Story"
    assert body["manuscript"]["kind"] == "manuscript"
    assert body["manuscript"]["word_count"] == 5
    assert [b["text"] for b in body["manuscript"]["blocks"]] == ["one two three", "four five"]


def test_export_404_when_project_absent(test_client, local_mode, mock_db):
    missing = str(ObjectId())
    assert test_client.get(f"/documents/{missing}/export").status_code == 404


def test_export_404_when_manuscript_absent(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)  # project, but never touched its manuscript
    assert test_client.get(f"/documents/{pid}/export").status_code == 404


def test_export_is_read_only_no_version_written(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "hi there"}]})

    test_client.get(f"/documents/{pid}/export")
    # export never writes a version row
    assert mock_db.doc_versions.count_documents({}) == 0


def test_build_export_helper_is_pure(local_mode, mock_db, test_client):
    """The timestamp comes from the route; the helper takes it as an argument so
    it stays deterministic/testable (Task 8)."""
    pid = _make_project(test_client, mock_db, title="Pure Helper")
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "abc"}]})

    payload = document_service.build_export(
        pid, exported_at="2026-07-26T00:00:00Z", source_label="Alex",
    )
    assert payload["exported_at"] == "2026-07-26T00:00:00Z"
    assert payload["source_label"] == "Alex"
    # round-trippable through JSON with no surprises
    json.dumps(payload)
