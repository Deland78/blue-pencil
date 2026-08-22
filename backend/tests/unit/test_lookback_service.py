# backend/tests/unit/test_lookback_service.py
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone
from bson import ObjectId

from app.models.lookback_miss import (
    LookbackMissCreate,
    MissCategory,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_miss_create(**overrides):
    defaults = dict(
        project_id="proj123",
        chapter_number=3,
        error_description="Character eye color changed from blue to green.",
        what_was_missed="Eye color was established as blue in chapter 1.",
        what_should_have_been_caught="Lookback should verify physical descriptions.",
        category=MissCategory.ENTITY_ERROR,
    )
    defaults.update(overrides)
    return LookbackMissCreate(**defaults)


def _make_miss_doc(**overrides):
    """Fake MongoDB document returned by find_one."""
    oid = overrides.pop("_id", ObjectId())
    defaults = dict(
        _id=oid,
        project_id="proj123",
        chapter_number=3,
        error_description="Eye color changed.",
        what_was_missed="Blue eyes in ch1.",
        what_should_have_been_caught="Check entity registry.",
        category="entity_error",
        reflected=False,
        created_at=datetime.now(timezone.utc),
    )
    defaults.update(overrides)
    return defaults


# ---------------------------------------------------------------------------
# record_miss
# ---------------------------------------------------------------------------

class TestRecordMiss:
    @patch("app.services.lookback_service.db")
    def test_stores_in_mongo(self, mock_db):
        from app.services.lookback_service import record_miss

        inserted_id = ObjectId()
        mock_collection = MagicMock()
        mock_collection.insert_one.return_value = MagicMock(inserted_id=inserted_id)
        doc = _make_miss_doc(_id=inserted_id)
        mock_collection.find_one.return_value = doc
        mock_db.db.lookback_misses = mock_collection

        data = _make_miss_create()
        result = record_miss(data)

        mock_collection.insert_one.assert_called_once()
        inserted = mock_collection.insert_one.call_args[0][0]
        assert inserted["project_id"] == "proj123"
        assert inserted["reflected"] is False
        assert "created_at" in inserted
        assert result["_id"] == str(inserted_id)


# ---------------------------------------------------------------------------
# get_misses
# ---------------------------------------------------------------------------

class TestGetMisses:
    @patch("app.services.lookback_service.db")
    def test_returns_all_misses(self, mock_db):
        from app.services.lookback_service import get_misses

        docs = [_make_miss_doc(), _make_miss_doc()]
        cursor = MagicMock()
        cursor.sort.return_value = cursor
        cursor.skip.return_value = cursor
        cursor.limit.return_value = docs
        mock_db.db.lookback_misses.find.return_value = cursor

        result = get_misses()
        assert len(result) == 2
        # ObjectIds should be serialized to strings
        for doc in result:
            assert isinstance(doc["_id"], str)

    @patch("app.services.lookback_service.db")
    def test_filters_by_project_id(self, mock_db):
        from app.services.lookback_service import get_misses

        cursor = MagicMock()
        cursor.sort.return_value = cursor
        cursor.skip.return_value = cursor
        cursor.limit.return_value = []
        mock_db.db.lookback_misses.find.return_value = cursor

        get_misses(project_id="proj123")
        query = mock_db.db.lookback_misses.find.call_args[0][0]
        assert query["project_id"] == "proj123"

    @patch("app.services.lookback_service.db")
    def test_filters_by_reflected(self, mock_db):
        from app.services.lookback_service import get_misses

        cursor = MagicMock()
        cursor.sort.return_value = cursor
        cursor.skip.return_value = cursor
        cursor.limit.return_value = []
        mock_db.db.lookback_misses.find.return_value = cursor

        get_misses(reflected=False)
        query = mock_db.db.lookback_misses.find.call_args[0][0]
        assert query["reflected"] is False

    @patch("app.services.lookback_service.db")
    def test_filters_by_category(self, mock_db):
        from app.services.lookback_service import get_misses

        cursor = MagicMock()
        cursor.sort.return_value = cursor
        cursor.skip.return_value = cursor
        cursor.limit.return_value = []
        mock_db.db.lookback_misses.find.return_value = cursor

        get_misses(category=MissCategory.TIMELINE_ERROR)
        query = mock_db.db.lookback_misses.find.call_args[0][0]
        assert query["category"] == "timeline_error"
