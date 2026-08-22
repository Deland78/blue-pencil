"""GET /projects enriches each card with the live manuscript word count and the
newest manuscript/concept edit stamp (GW3.6 slice 4 — Library sort + cards).

The Library sorts by ``last_edited_at`` and shows ``word_count`` + that date
instead of the target-length range. The backend computes both from the shared
``documents`` collection in one batched query; the sort itself is the frontend's.
"""
from datetime import datetime, timezone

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


def _make_project(mock_db, oid, title="A Story") -> str:
    r = mock_db.projects.insert_one({
        "title": title, "owner_id": oid, "genre": ["Fiction"],
        "target_audience": "adult", "description": "d", "deleted_at": None,
    })
    return str(r.inserted_id)


def _card(resp, pid):
    return next(p for p in resp.json() if p["id"] == pid)


def test_word_count_uses_manuscript_display_cache(test_client, mock_db, local_mode):
    oid = _owner_id(test_client, mock_db)
    pid = _make_project(mock_db, oid)
    mock_db.documents.insert_one({
        "project_id": pid, "kind": "manuscript", "word_count": 1234,
        "updated_at": datetime(2026, 7, 20, tzinfo=timezone.utc), "blocks": [],
    })

    card = _card(test_client.get("/projects/"), pid)
    assert card["word_count"] == 1234


def test_word_count_falls_back_to_summing_blocks(test_client, mock_db, local_mode):
    oid = _owner_id(test_client, mock_db)
    pid = _make_project(mock_db, oid)
    # No cached word_count → count words across the blocks (3 + 2 = 5).
    mock_db.documents.insert_one({
        "project_id": pid, "kind": "manuscript",
        "updated_at": datetime(2026, 7, 20, tzinfo=timezone.utc),
        "blocks": [{"text": "one two three"}, {"text": "four five"}],
    })

    card = _card(test_client.get("/projects/"), pid)
    assert card["word_count"] == 5


def test_last_edited_at_is_the_newest_of_manuscript_and_concept(test_client, mock_db, local_mode):
    oid = _owner_id(test_client, mock_db)
    pid = _make_project(mock_db, oid)
    mock_db.documents.insert_one({
        "project_id": pid, "kind": "manuscript", "word_count": 10,
        "updated_at": datetime(2026, 7, 20, tzinfo=timezone.utc), "blocks": [],
    })
    # The concept was edited later — it should win.
    concept_edit = datetime(2026, 7, 24, 9, 30, tzinfo=timezone.utc)
    mock_db.documents.insert_one({
        "project_id": pid, "kind": "concept",
        "updated_at": concept_edit, "blocks": [],
    })

    card = _card(test_client.get("/projects/"), pid)
    assert card["last_edited_at"].startswith("2026-07-24")


def test_project_with_no_docs_gets_zero_words_and_falls_back_to_its_own_stamp(
    test_client, mock_db, local_mode
):
    oid = _owner_id(test_client, mock_db)
    pid = _make_project(mock_db, oid)

    card = _card(test_client.get("/projects/"), pid)
    assert card["word_count"] == 0
    assert card["last_edited_at"] is not None  # falls back to the project's updated_at
