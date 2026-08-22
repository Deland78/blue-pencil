"""
Unit tests for version history models.
Tests the VersionEntry model and version tracking fields on content items.
"""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.models.project import (
    VersionEntry,
    ConceptItem,
    OutlineItem,
    ChapterItem,
)


class TestVersionEntry:
    """Tests for VersionEntry model validation."""

    def test_version_entry_has_required_fields(self):
        """Test that VersionEntry requires content, created_at, and source."""
        entry = VersionEntry(
            content="Test content",
            created_at=datetime.now(timezone.utc),
            source="user_edit"
        )
        assert entry.content == "Test content"
        assert entry.source == "user_edit"
        assert entry.created_at is not None

    def test_version_entry_with_editor_review(self):
        """Test VersionEntry can store optional editor_review."""
        review = {"overall_rating": 8, "summary": "Good work"}
        entry = VersionEntry(
            content="Test content",
            created_at=datetime.now(timezone.utc),
            source="ai_generation",
            editor_review=review
        )
        assert entry.editor_review == review

    def test_version_entry_source_values(self):
        """Test that source accepts both user_edit and ai_generation."""
        user_entry = VersionEntry(
            content="User content",
            created_at=datetime.now(timezone.utc),
            source="user_edit"
        )
        ai_entry = VersionEntry(
            content="AI content",
            created_at=datetime.now(timezone.utc),
            source="ai_generation"
        )
        assert user_entry.source == "user_edit"
        assert ai_entry.source == "ai_generation"

    def test_version_entry_missing_content_raises_error(self):
        """Test that missing content raises validation error."""
        with pytest.raises(ValidationError):
            VersionEntry(
                created_at=datetime.now(timezone.utc),
                source="user_edit"
            )

    def test_version_entry_missing_source_raises_error(self):
        """Test that missing source raises validation error."""
        with pytest.raises(ValidationError):
            VersionEntry(
                content="Test content",
                created_at=datetime.now(timezone.utc)
            )


class TestConceptItemVersionHistory:
    """Tests for version history fields on ConceptItem."""

    def test_concept_item_has_previous_version_field(self):
        """Test that ConceptItem has optional previous_version field."""
        concept = ConceptItem(content="Test concept")
        assert hasattr(concept, 'previous_version')
        assert concept.previous_version is None

    def test_concept_item_can_store_previous_version(self):
        """Test that ConceptItem can store a VersionEntry."""
        previous = VersionEntry(
            content="Previous content",
            created_at=datetime.now(timezone.utc),
            source="ai_generation",
            editor_review={"overall_rating": 7}
        )
        concept = ConceptItem(
            content="Current content",
            previous_version=previous
        )
        assert concept.previous_version is not None
        assert concept.previous_version.content == "Previous content"
        assert concept.previous_version.source == "ai_generation"

    def test_concept_item_has_last_modified_by_field(self):
        """Test that ConceptItem has last_modified_by field defaulting to 'ai'."""
        concept = ConceptItem(content="Test concept")
        assert hasattr(concept, 'last_modified_by')
        assert concept.last_modified_by == "ai"

    def test_concept_item_last_modified_by_can_be_user(self):
        """Test that last_modified_by can be set to 'user'."""
        concept = ConceptItem(content="Test concept", last_modified_by="user")
        assert concept.last_modified_by == "user"

    def test_concept_item_has_is_dirty_field(self):
        """Test that ConceptItem has is_dirty field defaulting to False."""
        concept = ConceptItem(content="Test concept")
        assert hasattr(concept, 'is_dirty')
        assert concept.is_dirty is False

    def test_concept_item_is_dirty_can_be_set(self):
        """Test that is_dirty can be set to True."""
        concept = ConceptItem(content="Test concept", is_dirty=True)
        assert concept.is_dirty is True


class TestOutlineItemVersionHistory:
    """Tests for version history fields on OutlineItem."""

    def test_outline_item_has_previous_version_field(self):
        """Test that OutlineItem has optional previous_version field."""
        outline = OutlineItem(content="Test outline")
        assert hasattr(outline, 'previous_version')
        assert outline.previous_version is None

    def test_outline_item_can_store_previous_version(self):
        """Test that OutlineItem can store a VersionEntry."""
        previous = VersionEntry(
            content="Previous outline",
            created_at=datetime.now(timezone.utc),
            source="user_edit"
        )
        outline = OutlineItem(
            content="Current outline",
            previous_version=previous
        )
        assert outline.previous_version is not None
        assert outline.previous_version.content == "Previous outline"

    def test_outline_item_has_last_modified_by_field(self):
        """Test that OutlineItem has last_modified_by field."""
        outline = OutlineItem(content="Test outline")
        assert hasattr(outline, 'last_modified_by')
        assert outline.last_modified_by == "ai"

    def test_outline_item_has_is_dirty_field(self):
        """Test that OutlineItem has is_dirty field."""
        outline = OutlineItem(content="Test outline")
        assert hasattr(outline, 'is_dirty')
        assert outline.is_dirty is False


class TestChapterItemVersionHistory:
    """Tests for version history fields on ChapterItem."""

    def test_chapter_item_has_previous_version_field(self):
        """Test that ChapterItem has optional previous_version field."""
        chapter = ChapterItem(content="Test chapter")
        assert hasattr(chapter, 'previous_version')
        assert chapter.previous_version is None

    def test_chapter_item_can_store_previous_version(self):
        """Test that ChapterItem can store a VersionEntry."""
        previous = VersionEntry(
            content="Previous chapter content",
            created_at=datetime.now(timezone.utc),
            source="ai_generation",
            editor_review={"prose_quality": 8}
        )
        chapter = ChapterItem(
            content="Current chapter",
            previous_version=previous
        )
        assert chapter.previous_version is not None
        assert chapter.previous_version.content == "Previous chapter content"
        assert chapter.previous_version.editor_review == {"prose_quality": 8}

    def test_chapter_item_has_last_modified_by_field(self):
        """Test that ChapterItem has last_modified_by field."""
        chapter = ChapterItem(content="Test chapter")
        assert hasattr(chapter, 'last_modified_by')
        assert chapter.last_modified_by == "ai"

    def test_chapter_item_has_is_dirty_field(self):
        """Test that ChapterItem has is_dirty field."""
        chapter = ChapterItem(content="Test chapter")
        assert hasattr(chapter, 'is_dirty')
        assert chapter.is_dirty is False


class TestVersionHistoryIntegration:
    """Integration tests for version history workflow."""

    def test_version_entry_json_serialization(self):
        """Test that VersionEntry can be serialized to JSON."""
        entry = VersionEntry(
            content="Test content",
            created_at=datetime.now(timezone.utc),
            source="user_edit",
            editor_review={"rating": 8}
        )
        json_dict = entry.model_dump()
        assert "content" in json_dict
        assert "source" in json_dict
        assert "editor_review" in json_dict

    def test_concept_with_version_serialization(self):
        """Test that ConceptItem with previous_version serializes correctly."""
        previous = VersionEntry(
            content="Previous",
            created_at=datetime.now(timezone.utc),
            source="ai_generation"
        )
        concept = ConceptItem(
            content="Current",
            previous_version=previous,
            last_modified_by="user",
            is_dirty=True
        )
        json_dict = concept.model_dump()
        assert json_dict["previous_version"] is not None
        assert json_dict["previous_version"]["content"] == "Previous"
        assert json_dict["last_modified_by"] == "user"
        assert json_dict["is_dirty"] is True
