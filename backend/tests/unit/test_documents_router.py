"""Tests for the manuscript router (Phase 1): the HTTP surface under
``/projects/{project_id}/manuscript``.

The router is a thin layer over ``document_service`` — these tests exercise the
translation it owns: get-or-create on first access, ValueError -> 422,
None -> 404, ``_id`` -> ``id`` in responses, and version/diff/restore wiring.

Uses the conftest ``test_client`` + mongomock fixtures with local-profile mode
(Phase 0) so no auth headers are needed.
"""

import pytest
from bson import ObjectId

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


def _make_project(test_client, mock_db) -> str:
    """Create a project owned by the implicit local user; return its id string."""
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


def test_get_manuscript_creates_on_first_access(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)

    resp = test_client.get(f"/projects/{pid}/manuscript")
    assert resp.status_code == 200
    body = resp.json()
    assert "id" in body and "_id" not in body
    assert body["kind"] == "manuscript"
    assert body["blocks"] == []
    assert body["version_count"] == 0
    assert mock_db.documents.count_documents({"project_id": pid}) == 1

    # idempotent: a second GET returns the same document, not a new one
    again = test_client.get(f"/projects/{pid}/manuscript")
    assert again.json()["id"] == body["id"]
    assert mock_db.documents.count_documents({"project_id": pid}) == 1


def test_put_blocks_roundtrip(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)

    resp = test_client.put(
        f"/projects/{pid}/manuscript",
        json={"blocks": [{"text": "one two three"}, {"text": "four five"}]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["word_count"] == 5
    assert len(body["blocks"]) == 2

    got = test_client.get(f"/projects/{pid}/manuscript").json()
    assert [b["text"] for b in got["blocks"]] == ["one two three", "four five"]


def test_snapshot_endpoint(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "hello world"}]})

    resp = test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={"name": "first cut"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["number"] == 1
    assert body["name"] == "first cut"
    assert "id" in body and "_id" not in body

    # name omitted -> auto-named v{n}
    resp2 = test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={})
    assert resp2.status_code == 200
    assert resp2.json()["number"] == 2
    assert resp2.json()["name"] == "v2"

    # no body at all -> still 200 with an auto-name
    resp3 = test_client.post(f"/projects/{pid}/docs/manuscript/snapshot")
    assert resp3.status_code == 200
    assert resp3.json()["number"] == 3
    assert resp3.json()["name"] == "v3"


def test_versions_and_single_version_endpoints(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "alpha"}]})
    test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={"name": "one"})
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "beta"}]})
    test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={"name": "two"})

    versions = test_client.get(f"/projects/{pid}/docs/manuscript/versions").json()
    assert len(versions) == 2
    assert versions[0]["number"] == 2  # newest first
    assert all("id" in v and "_id" not in v for v in versions)
    assert "blocks" not in versions[0]  # list omits blocks

    single = test_client.get(f"/projects/{pid}/docs/manuscript/versions/1").json()
    assert single["number"] == 1
    assert "blocks" in single
    assert [b["text"] for b in single["blocks"]] == ["alpha"]

    assert test_client.get(f"/projects/{pid}/docs/manuscript/versions/99").status_code == 404


def test_diff_endpoint(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "alpha"}]})
    test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={})
    test_client.put(
        f"/projects/{pid}/manuscript",
        json={"blocks": [{"text": "alpha"}, {"text": "beta"}]},
    )
    test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={})

    resp = test_client.get(f"/projects/{pid}/docs/manuscript/diff", params={"from_n": 1, "to_n": 2})
    assert resp.status_code == 200
    ops = resp.json()
    assert any(o["op"] == "same" and o["text"] == "alpha" for o in ops)
    assert any(o["op"] == "add" and o["text"] == "beta" for o in ops)

    missing = test_client.get(f"/projects/{pid}/docs/manuscript/diff", params={"from_n": 1, "to_n": 99})
    assert missing.status_code == 404


def test_restore_endpoint(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "original"}]})
    test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={})  # v1
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "changed"}]})

    resp = test_client.post(f"/projects/{pid}/docs/manuscript/restore", json={"number": 1})
    assert resp.status_code == 200
    body = resp.json()
    assert "id" in body and "_id" not in body
    assert [b["text"] for b in body["blocks"]] == ["original"]  # content restored

    assert test_client.post(
        f"/projects/{pid}/docs/manuscript/restore", json={"number": 99}
    ).status_code == 404


def test_restore_stale_maps_to_409(test_client, local_mode, mock_db, monkeypatch):
    """GW3 P0: a StaleFixError from restore (manuscript changed under it) surfaces
    as 409, not a 500 (parity with accept_fix)."""
    from app.services import document_service as ds

    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "original"}]})
    test_client.post(f"/projects/{pid}/docs/manuscript/snapshot", json={})  # v1

    def boom(*args, **kwargs):
        raise ds.StaleFixError("changed under you")

    monkeypatch.setattr(ds, "restore", boom)
    resp = test_client.post(f"/projects/{pid}/docs/manuscript/restore", json={"number": 1})
    assert resp.status_code == 409


def test_unknown_project_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())  # valid id shape, no such project
    resp = test_client.get(f"/projects/{missing}/manuscript")
    assert resp.status_code == 404


def test_invalid_blocks_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.put(
        f"/projects/{pid}/manuscript",
        json={"blocks": [{"type": "heading", "level": 9}]},  # level out of 1..3
    )
    assert resp.status_code == 422


def test_put_blocks_with_current_token_ok(test_client, local_mode, mock_db):
    """Frozen-contract addendum (Phase 4 J8): the PUT accepts an OPTIONAL
    ``expected_updated_at``; echoing the last-read token back lands the save."""
    pid = _make_project(test_client, mock_db)
    first = test_client.put(f"/projects/{pid}/manuscript",
                            json={"blocks": [{"text": "hello"}]}).json()

    resp = test_client.put(
        f"/projects/{pid}/manuscript",
        json={"blocks": [{"text": "hello edited"}],
              "expected_updated_at": first["updated_at"]},
    )
    assert resp.status_code == 200
    assert resp.json()["blocks"][0]["text"] == "hello edited"


def test_put_blocks_stale_token_409(test_client, local_mode, mock_db):
    """A stale token 409s ("manuscript changed under you") instead of silently
    deleting whatever landed since the client's read — the §12 invariant now
    applied to the manuscript."""
    pid = _make_project(test_client, mock_db)
    first = test_client.put(f"/projects/{pid}/manuscript",
                            json={"blocks": [{"text": "hello"}]}).json()
    stale = first["updated_at"]
    test_client.put(f"/projects/{pid}/manuscript",
                    json={"blocks": [{"text": "hello"}, {"text": "appended"}]})

    resp = test_client.put(
        f"/projects/{pid}/manuscript",
        json={"blocks": [{"text": "hello edited"}], "expected_updated_at": stale},
    )
    assert resp.status_code == 409
    assert "changed under you" in resp.json()["detail"]
    # Nothing was clobbered.
    read_back = test_client.get(f"/projects/{pid}/manuscript").json()
    assert [b["text"] for b in read_back["blocks"]] == ["hello", "appended"]


def test_docs_kind_version_surface_both_kinds(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "ms"}]})
    # concept content via the frozen /story surface (expected_updated_at REQUIRED there)
    concept = test_client.get(f"/projects/{pid}/story/concept").json()
    test_client.put(f"/projects/{pid}/story/concept/blocks",
                    json={"blocks": [{"text": "concept"}],
                          "expected_updated_at": concept["updated_at"]})

    for kind, text in (("manuscript", "ms"), ("concept", "concept")):
        snap = test_client.post(f"/projects/{pid}/docs/{kind}/snapshot", json={"name": "one"})
        assert snap.status_code == 200 and snap.json()["number"] >= 1
        listing = test_client.get(f"/projects/{pid}/docs/{kind}/versions").json()
        assert listing and all("id" in v and "_id" not in v for v in listing)
        one = test_client.get(f"/projects/{pid}/docs/{kind}/versions/{snap.json()['number']}")
        assert one.status_code == 200
        assert any(b["text"] == text for b in one.json()["blocks"])

    assert test_client.post(f"/projects/{pid}/docs/concept/restore",
                            json={"number": 1}).status_code == 200
    assert test_client.post(f"/projects/{pid}/docs/concept/restore",
                            json={"number": 99}).status_code == 404
    assert test_client.get(f"/projects/{pid}/docs/concept/versions/99").status_code == 404
    missing = test_client.get(f"/projects/{pid}/docs/concept/diff",
                              params={"from_n": 1, "to_n": 99})
    assert missing.status_code == 404


def test_docs_unknown_kind_is_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    assert test_client.get(f"/projects/{pid}/docs/beats/versions").status_code == 422


def test_old_manuscript_version_routes_are_gone(test_client, local_mode, mock_db):
    """Spec §4: same-PR deletion. GET/PUT of the DOC survive unchanged."""
    pid = _make_project(test_client, mock_db)
    assert test_client.get(f"/projects/{pid}/manuscript").status_code == 200      # frozen
    assert test_client.post(f"/projects/{pid}/manuscript/snapshot", json={}).status_code == 404
    assert test_client.get(f"/projects/{pid}/manuscript/versions").status_code == 404
    assert test_client.get(f"/projects/{pid}/manuscript/diff",
                           params={"from_n": 1, "to_n": 2}).status_code == 404
    assert test_client.post(f"/projects/{pid}/manuscript/restore",
                            json={"number": 1}).status_code == 404


def test_restore_409_detail_is_doc_scoped(test_client, local_mode, mock_db, monkeypatch):
    """Spec §4: restore's 409 copy names the doc kind (concept rail must not say 'manuscript')."""
    from app.services import document_service as ds
    pid = _make_project(test_client, mock_db)
    test_client.put(f"/projects/{pid}/manuscript", json={"blocks": [{"text": "ms"}]})

    def boom(*args, **kwargs):
        raise ds.StaleFixError("changed under you")

    monkeypatch.setattr(ds, "restore", boom)
    ms = test_client.post(f"/projects/{pid}/docs/manuscript/restore", json={"number": 1})
    assert ms.status_code == 409
    assert ms.json()["detail"] == "The manuscript changed under you while restoring — reload and retry."
    concept = test_client.post(f"/projects/{pid}/docs/concept/restore", json={"number": 1})
    assert concept.status_code == 409
    assert concept.json()["detail"] == "The concept changed under you while restoring — reload and retry."
