# backend/tests/unit/test_lookback_models.py
import pytest
from datetime import datetime, timezone

from app.models.lookback_miss import (
    MissCategory,
    LookbackMissCreate,
    LookbackMissResponse,
)


class TestMissCategory:
    def test_all_categories_exist(self):
        values = [c.value for c in MissCategory]
        assert "entity_error" in values
        assert "timeline_error" in values
        assert "foreshadowing_error" in values
        assert "knowledge_error" in values

    def test_enum_count(self):
        assert len(MissCategory) == 4

    def test_string_enum(self):
        assert MissCategory.ENTITY_ERROR == "entity_error"
        assert isinstance(MissCategory.ENTITY_ERROR, str)


class TestLookbackMissCreate:
    def test_valid_miss(self):
        miss = LookbackMissCreate(
            project_id="proj123",
            chapter_number=3,
            error_description="Character's eye color changed from blue to green.",
            what_was_missed="Eye color was established as blue in chapter 1.",
            what_should_have_been_caught="Lookback should verify physical descriptions against entity registry.",
            category=MissCategory.ENTITY_ERROR,
        )
        assert miss.project_id == "proj123"
        assert miss.chapter_number == 3
        assert miss.category == MissCategory.ENTITY_ERROR

    def test_empty_project_id_rejected(self):
        with pytest.raises(ValueError):
            LookbackMissCreate(
                project_id="",
                chapter_number=1,
                error_description="desc",
                what_was_missed="missed",
                what_should_have_been_caught="caught",
                category=MissCategory.ENTITY_ERROR,
            )

    def test_chapter_number_zero_rejected(self):
        with pytest.raises(ValueError):
            LookbackMissCreate(
                project_id="proj123",
                chapter_number=0,
                error_description="desc",
                what_was_missed="missed",
                what_should_have_been_caught="caught",
                category=MissCategory.TIMELINE_ERROR,
            )

    def test_negative_chapter_rejected(self):
        with pytest.raises(ValueError):
            LookbackMissCreate(
                project_id="proj123",
                chapter_number=-1,
                error_description="desc",
                what_was_missed="missed",
                what_should_have_been_caught="caught",
                category=MissCategory.TIMELINE_ERROR,
            )

    def test_empty_error_description_rejected(self):
        with pytest.raises(ValueError):
            LookbackMissCreate(
                project_id="proj123",
                chapter_number=1,
                error_description="",
                what_was_missed="missed",
                what_should_have_been_caught="caught",
                category=MissCategory.ENTITY_ERROR,
            )

    def test_empty_what_was_missed_rejected(self):
        with pytest.raises(ValueError):
            LookbackMissCreate(
                project_id="proj123",
                chapter_number=1,
                error_description="desc",
                what_was_missed="",
                what_should_have_been_caught="caught",
                category=MissCategory.ENTITY_ERROR,
            )

    def test_empty_what_should_have_been_caught_rejected(self):
        with pytest.raises(ValueError):
            LookbackMissCreate(
                project_id="proj123",
                chapter_number=1,
                error_description="desc",
                what_was_missed="missed",
                what_should_have_been_caught="",
                category=MissCategory.ENTITY_ERROR,
            )

    def test_all_categories_accepted(self):
        for cat in MissCategory:
            miss = LookbackMissCreate(
                project_id="proj123",
                chapter_number=1,
                error_description="desc",
                what_was_missed="missed",
                what_should_have_been_caught="caught",
                category=cat,
            )
            assert miss.category == cat


class TestLookbackMissResponse:
    def test_valid_response(self):
        resp = LookbackMissResponse(
            _id="abc123",
            project_id="proj123",
            chapter_number=3,
            error_description="Eye color changed.",
            what_was_missed="Blue eyes established in ch1.",
            what_should_have_been_caught="Check entity registry.",
            category=MissCategory.ENTITY_ERROR,
            reflected=False,
            created_at=datetime.now(timezone.utc),
        )
        assert resp.id == "abc123"
        assert resp.reflected is False

    def test_populate_by_name(self):
        """Response model should accept both 'id' and '_id'."""
        resp = LookbackMissResponse(
            id="abc123",
            project_id="proj123",
            chapter_number=3,
            error_description="desc",
            what_was_missed="missed",
            what_should_have_been_caught="caught",
            category=MissCategory.TIMELINE_ERROR,
            reflected=True,
            created_at=datetime.now(timezone.utc),
        )
        assert resp.id == "abc123"

    def test_reflected_default_not_set(self):
        """reflected has no default — it must be explicitly provided."""
        with pytest.raises(ValueError):
            LookbackMissResponse(
                _id="abc123",
                project_id="proj123",
                chapter_number=3,
                error_description="desc",
                what_was_missed="missed",
                what_should_have_been_caught="caught",
                category=MissCategory.ENTITY_ERROR,
                # reflected omitted
                created_at=datetime.now(timezone.utc),
            )
