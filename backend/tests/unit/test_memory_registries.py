"""Tests for MongoDB registry APIs (foreshadowing, entity, rolling summary, character moments)."""
from unittest.mock import patch, MagicMock

import pytest

_SVC = "app.services.memory_service"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_db():
    """Provides a mock MongoDB database object via db.db."""
    with patch(f"{_SVC}.db") as mock_database:
        mock_database.db = MagicMock()
        yield mock_database.db


@pytest.fixture
def service(mock_db):
    """MemoryService with mocked MongoDB."""
    from app.services.memory_service import MemoryService
    yield MemoryService()


# ---------------------------------------------------------------------------
# Foreshadowing Registry
# ---------------------------------------------------------------------------


class TestAddForeshadowing:
    def test_inserts_document_with_open_status(self, service, mock_db):
        service.add_foreshadowing(
            project_id="proj1",
            element="Tom pocketed the note",
            chapter_planted=2,
            intended_resolution="Tom calls Jane in climax",
            protection_notes="Do NOT have Tom lose the note",
        )
        mock_db.foreshadowing.insert_one.assert_called_once()
        doc = mock_db.foreshadowing.insert_one.call_args[0][0]
        assert doc["project_id"] == "proj1"
        assert doc["element"] == "Tom pocketed the note"
        assert doc["chapter_planted"] == 2
        assert doc["intended_resolution"] == "Tom calls Jane in climax"
        assert doc["protection_notes"] == "Do NOT have Tom lose the note"
        assert doc["status"] == "open"

    def test_returns_inserted_id(self, service, mock_db):
        mock_db.foreshadowing.insert_one.return_value = MagicMock(inserted_id="abc123")
        result = service.add_foreshadowing(
            project_id="proj1",
            element="A clue",
            chapter_planted=1,
            intended_resolution="Reveal later",
        )
        assert result == "abc123"


class TestGetForeshadowingRegistry:
    def test_returns_open_items_for_project(self, service, mock_db):
        mock_db.foreshadowing.find.return_value = [
            {"element": "note", "status": "open", "chapter_planted": 2},
            {"element": "ring", "status": "open", "chapter_planted": 5},
        ]
        items = service.get_foreshadowing_registry("proj1")
        mock_db.foreshadowing.find.assert_called_once_with(
            {"project_id": "proj1", "status": "open"}
        )
        assert len(items) == 2
        assert items[0]["element"] == "note"
        assert items[1]["element"] == "ring"

    def test_returns_empty_list_when_no_items(self, service, mock_db):
        mock_db.foreshadowing.find.return_value = []
        items = service.get_foreshadowing_registry("proj1")
        assert items == []


class TestResolveForeshadowing:
    def test_updates_status_to_resolved(self, service, mock_db):
        service.resolve_foreshadowing("proj1", "item-id-123", chapter_resolved=28)
        mock_db.foreshadowing.update_one.assert_called_once()
        args = mock_db.foreshadowing.update_one.call_args
        # Filter should match project and item
        filter_doc = args[0][0]
        assert filter_doc["_id"] == "item-id-123"
        assert filter_doc["project_id"] == "proj1"
        # Update should set status and chapter_resolved
        update_doc = args[0][1]
        assert update_doc["$set"]["status"] == "resolved"
        assert update_doc["$set"]["chapter_resolved"] == 28


# ---------------------------------------------------------------------------
# Entity Registry
# ---------------------------------------------------------------------------


class TestUpdateEntity:
    def test_upserts_entity_with_fields(self, service, mock_db):
        service.update_entity("proj1", "Tom", {
            "emotional_state": "angry",
            "key_knowledge": ["knows Jane lied"],
        })
        mock_db.entity_registry.update_one.assert_called_once()
        args = mock_db.entity_registry.update_one.call_args
        filter_doc = args[0][0]
        assert filter_doc["project_id"] == "proj1"
        assert filter_doc["entity_name"] == "Tom"
        update_doc = args[0][1]
        assert update_doc["$set"]["emotional_state"] == "angry"
        assert update_doc["$set"]["key_knowledge"] == ["knows Jane lied"]
        # Should be an upsert
        assert args[1]["upsert"] is True


class TestGetEntityRegistry:
    def test_returns_all_entities_for_project(self, service, mock_db):
        mock_db.entity_registry.find.return_value = [
            {"entity_name": "Tom", "emotional_state": "angry"},
            {"entity_name": "Jane", "emotional_state": "calm"},
        ]
        entities = service.get_entity_registry("proj1")
        mock_db.entity_registry.find.assert_called_once_with(
            {"project_id": "proj1"}
        )
        assert len(entities) == 2
        assert entities[0]["entity_name"] == "Tom"
        assert entities[1]["entity_name"] == "Jane"

    def test_returns_empty_list_when_no_entities(self, service, mock_db):
        mock_db.entity_registry.find.return_value = []
        entities = service.get_entity_registry("proj1")
        assert entities == []


# ---------------------------------------------------------------------------
# Character Moments
# ---------------------------------------------------------------------------


class TestRecordCharacterMoment:
    def test_inserts_moment_document(self, service, mock_db):
        service.record_character_moment(
            project_id="proj1",
            character="Tom",
            chapter=2,
            moment_type="reaction",
            description="Tom's jaw set in anger",
        )
        mock_db.character_moments.insert_one.assert_called_once()
        doc = mock_db.character_moments.insert_one.call_args[0][0]
        assert doc["project_id"] == "proj1"
        assert doc["character"] == "Tom"
        assert doc["chapter"] == 2
        assert doc["moment_type"] == "reaction"
        assert doc["description"] == "Tom's jaw set in anger"


# ---------------------------------------------------------------------------
# Rolling Summary
# ---------------------------------------------------------------------------


class TestUpdateRollingSummary:
    def test_upserts_chapter_summary(self, service, mock_db):
        service.update_rolling_summary(
            "proj1", chapter_number=3, full_summary="Chapter 3 summary text"
        )
        mock_db.rolling_summaries.update_one.assert_called_once()
        args = mock_db.rolling_summaries.update_one.call_args
        filter_doc = args[0][0]
        assert filter_doc["project_id"] == "proj1"
        assert filter_doc["chapter_number"] == 3
        update_doc = args[0][1]
        assert update_doc["$set"]["full_summary"] == "Chapter 3 summary text"
        assert args[1]["upsert"] is True


class TestGetRollingSummaryTiered:
    def test_recent_chapters_get_full_detail(self, service, mock_db):
        """Chapters within 2 of current get full text."""
        mock_db.rolling_summaries.find.return_value = [
            {"chapter_number": 4, "full_summary": "Full ch4 " * 50},
            {"chapter_number": 5, "full_summary": "Full ch5 " * 50},
        ]
        summary = service.get_rolling_summary("proj1", current_chapter=5)
        assert isinstance(summary, str)
        # Both chapters are within 2 of current (5), so full text preserved
        assert "Full ch4" in summary
        assert "Full ch5" in summary

    def test_mid_range_chapters_get_compressed(self, service, mock_db):
        """Chapters within 5 but not within 2 get first 300 chars."""
        long_text = "X" * 600
        mock_db.rolling_summaries.find.return_value = [
            {"chapter_number": 1, "full_summary": long_text},
            {"chapter_number": 5, "full_summary": "Recent ch5"},
        ]
        summary = service.get_rolling_summary("proj1", current_chapter=5)
        assert isinstance(summary, str)
        # Chapter 1 is 4 away from 5 (within 5 but not within 2) -> 300 chars
        # Should NOT contain the full 600-char text
        # The summary should contain at most 300 X's from chapter 1
        lines = summary.split("\n")
        ch1_line = [l for l in lines if "Chapter 1" in l]
        assert len(ch1_line) > 0
        # Chapter 1 content should be truncated
        ch1_content = ch1_line[0]
        assert len(ch1_content) < 600

    def test_old_chapters_get_heavily_compressed(self, service, mock_db):
        """Chapters more than 5 away get first 100 chars."""
        long_text = "Y" * 600
        mock_db.rolling_summaries.find.return_value = [
            {"chapter_number": 1, "full_summary": long_text},
            {"chapter_number": 10, "full_summary": "Recent ch10"},
        ]
        summary = service.get_rolling_summary("proj1", current_chapter=10)
        assert isinstance(summary, str)
        # Chapter 1 is 9 away from 10 (>5) -> 100 chars max
        lines = summary.split("\n")
        ch1_line = [l for l in lines if "Chapter 1" in l]
        assert len(ch1_line) > 0
        ch1_content = ch1_line[0]
        assert len(ch1_content) < 200  # well under 600

    def test_returns_empty_string_when_no_summaries(self, service, mock_db):
        mock_db.rolling_summaries.find.return_value = []
        summary = service.get_rolling_summary("proj1", current_chapter=5)
        assert summary == ""

    def test_sorted_by_chapter_number(self, service, mock_db):
        mock_db.rolling_summaries.find.return_value = [
            {"chapter_number": 3, "full_summary": "Ch3 text"},
            {"chapter_number": 1, "full_summary": "Ch1 text"},
            {"chapter_number": 2, "full_summary": "Ch2 text"},
        ]
        summary = service.get_rolling_summary("proj1", current_chapter=3)
        # Output should appear in chapter order
        ch1_pos = summary.index("Ch1")
        ch2_pos = summary.index("Ch2")
        ch3_pos = summary.index("Ch3")
        assert ch1_pos < ch2_pos < ch3_pos


# ---------------------------------------------------------------------------
# Character Moments (getter)
# ---------------------------------------------------------------------------


class TestGetCharacterMoments:
    def test_returns_all_moments_for_project(self, service, mock_db):
        mock_db.character_moments.find.return_value = [
            {"project_id": "p1", "character": "Alice", "chapter": 1,
             "moment_type": "decision", "description": "Chose to fight"},
            {"project_id": "p1", "character": "Bob", "chapter": 2,
             "moment_type": "revelation", "description": "Learned the truth"},
        ]
        moments = service.get_character_moments("p1")
        assert len(moments) == 2
        assert moments[0]["character"] == "Alice"
        assert moments[1]["character"] == "Bob"

    def test_filters_by_chapter_range(self, service, mock_db):
        mock_db.character_moments.find.return_value = []
        service.get_character_moments("p1", chapter_min=2, chapter_max=4)
        query = mock_db.character_moments.find.call_args[0][0]
        assert query["project_id"] == "p1"
        assert query["chapter"]["$gte"] == 2
        assert query["chapter"]["$lte"] == 4

    def test_filters_by_chapter_min_only(self, service, mock_db):
        mock_db.character_moments.find.return_value = []
        service.get_character_moments("p1", chapter_min=3)
        query = mock_db.character_moments.find.call_args[0][0]
        assert query["chapter"]["$gte"] == 3
        assert "$lte" not in query["chapter"]

    def test_filters_by_chapter_max_only(self, service, mock_db):
        mock_db.character_moments.find.return_value = []
        service.get_character_moments("p1", chapter_max=5)
        query = mock_db.character_moments.find.call_args[0][0]
        assert query["chapter"]["$lte"] == 5
        assert "$gte" not in query["chapter"]

    def test_no_chapter_filter(self, service, mock_db):
        mock_db.character_moments.find.return_value = []
        service.get_character_moments("p1")
        query = mock_db.character_moments.find.call_args[0][0]
        assert query == {"project_id": "p1"}

    def test_returns_empty_list_when_no_moments(self, service, mock_db):
        mock_db.character_moments.find.return_value = []
        moments = service.get_character_moments("p1")
        assert moments == []
