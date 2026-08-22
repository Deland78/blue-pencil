"""GW3 Phase 0 data-safety end-to-end tests (full API stack).

Roadmap "GW3 Phase 0" Done-means 1 (U2 repro: delete most of the manuscript,
let autosave fire, an `auto` snapshot from before the deletion restores the
text) and Done-means 2 (auto snapshots cap at 20 per document; manual/restore
kinds never pruned). These drive the real router -> document_service -> storage
path through the FastAPI TestClient, matching the repo's harness
(conftest ``test_client`` + ``mock_db`` mongomock substrate, local-profile mode).

The same machinery was additionally verified against a live MongoDB by a
standalone service-level run (25 auto writes -> 20 retained, manual untouched).
"""

from datetime import datetime, timedelta, timezone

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


def _make_project(test_client, mock_db) -> str:
    test_client.get("/projects/")  # lazily creates the implicit "local" user
    user = mock_db.users.find_one({"username": "local"})
    result = mock_db.projects.insert_one({
        "title": "Data-safety story",
        "owner_id": str(user["_id"]),
        "genre": ["Science Fiction"],
        "target_audience": "General Audience",
        "description": "d",
        "deleted_at": None,
    })
    return str(result.inserted_id)


def _words(n: int) -> str:
    return " ".join(f"w{i}" for i in range(n))


def _put(test_client, pid, text):
    resp = test_client.put(
        f"/projects/{pid}/manuscript", json={"blocks": [{"text": text}]}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- Done-means 1: U2 repro — deletion + autosave is recoverable --------------

def test_u2_deletion_then_autosave_is_recoverable(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    original_text = _words(500)

    _put(test_client, pid, original_text)        # ~500 words, first save
    _put(test_client, pid, _words(3))            # 90%+ deleted (backspace + autosave)

    versions = test_client.get(f"/projects/{pid}/docs/manuscript/versions").json()
    autos = [v for v in versions if v["kind"] == "auto"]
    assert len(autos) == 1
    assert "before large deletion" in autos[0]["name"]

    # the auto snapshot holds the pre-deletion text
    snap = test_client.get(
        f"/projects/{pid}/docs/manuscript/versions/{autos[0]['number']}"
    ).json()
    assert " ".join(b["text"] for b in snap["blocks"]) == original_text

    # restoring it brings the manuscript back (history grows, nothing lost)
    restored = test_client.post(
        f"/projects/{pid}/docs/manuscript/restore", json={"number": autos[0]["number"]}
    )
    assert restored.status_code == 200
    got = test_client.get(f"/projects/{pid}/manuscript").json()
    assert " ".join(b["text"] for b in got["blocks"]) == original_text


# --- Done-means 2: rolling cap at 20 autos; other kinds never pruned ----------

def test_auto_snapshots_cap_at_20_manual_never_pruned(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)

    _put(test_client, pid, _words(40))
    snap = test_client.post(
        f"/projects/{pid}/docs/manuscript/snapshot", json={"name": "manual baseline"}
    )
    assert snap.status_code == 200

    # Drive the rolling cadence: age every version past the 10-min interval each
    # iteration so the next autosave checkpoints the (distinct) pre-save state.
    stale = datetime.now(timezone.utc) - timedelta(minutes=11)
    for i in range(25):
        mock_db.doc_versions.update_many({}, {"$set": {"created_at": stale}})
        _put(test_client, pid, _words(40) + f" edit{i}")

    versions = test_client.get(f"/projects/{pid}/docs/manuscript/versions").json()
    autos = [v for v in versions if v["kind"] == "auto"]
    manuals = [v for v in versions if v["kind"] == "manual"]

    assert len(autos) == 20                      # capped, oldest pruned
    assert len(manuals) == 1                     # manual baseline never pruned
    assert manuals[0]["name"].endswith("manual baseline")
