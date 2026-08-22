"""Tests for Project model story_type integration (short forms only)."""
import importlib

import pytest
from pydantic import ValidationError
from app.models.project import ProjectCreate, Project, OutlineItem, ChapterItem
from app.models.story_types import StoryType


def _short_story_body(**overrides):
    body = dict(
        title="Test Short", genre=["Mystery"], target_audience="Adult 25+",
        description="A test short story", story_type="short_story",
        total_word_count_min=1000, total_word_count_max=15000,
    )
    body.update(overrides)
    return body


def _flash_fiction_body(**overrides):
    body = dict(
        title="Test Flash", genre=["Literary Fiction"], target_audience="Adult 25+",
        description="A test flash", story_type="flash_fiction",
        total_word_count_min=100, total_word_count_max=1000,
    )
    body.update(overrides)
    return body


class TestProjectCreateStoryType:
    def test_short_story_body_succeeds(self):
        p = ProjectCreate(**_short_story_body())
        assert p.story_type == StoryType.SHORT_STORY

    def test_flash_fiction_body_succeeds(self):
        p = ProjectCreate(**_flash_fiction_body())
        assert p.story_type == StoryType.FLASH_FICTION

    def test_novel_is_no_longer_a_valid_type(self):
        # "novel" is a retired enum value — creating a project with it must be
        # rejected outright (the long-form types were dropped in GW3 B4).
        with pytest.raises(ValidationError):
            ProjectCreate(**_short_story_body(story_type="novel"))

    def test_novella_and_trilogy_also_rejected(self):
        for retired in ("novella", "trilogy"):
            with pytest.raises(ValidationError):
                ProjectCreate(**_short_story_body(story_type=retired))

    def test_story_type_required_on_create(self):
        with pytest.raises(ValidationError, match="story_type"):
            ProjectCreate(
                title="Missing Type", genre=["Fantasy"], target_audience="Adult 25+",
                description="A test", total_word_count_min=1000, total_word_count_max=15000,
            )


class TestProjectReadBackwardsCompat:
    def test_legacy_project_defaults_to_short_story(self):
        p = Project(
            _id="abc123", owner_id="user1", title="Legacy",
            genre=["Fantasy"], target_audience="Adult 25+", description="Old project",
        )
        assert p.story_type == StoryType.SHORT_STORY
        assert p.total_word_count_min == 1000
        assert p.total_word_count_max == 15000


class TestOutlineItemBookNumber:
    def test_book_number_defaults_to_none(self):
        item = OutlineItem(content="test")
        assert item.book_number is None

    def test_book_number_can_be_set(self):
        item = OutlineItem(content="test", book_number=2)
        assert item.book_number == 2


class TestChapterItemBookNumber:
    def test_book_number_defaults_to_none(self):
        item = ChapterItem(content="test")
        assert item.book_number is None

    def test_book_number_can_be_set(self):
        item = ChapterItem(content="test", book_number=1)
        assert item.book_number == 1


class TestStoryTypeImmutability:
    """Tests for the update endpoint's story_type immutability check."""
    def test_can_change_type_when_no_content(self):
        from app.routers.projects import _check_story_type_immutability
        project_doc = {"outlines": [], "chapters": []}
        _check_story_type_immutability(project_doc, "flash_fiction", "short_story")

    def test_cannot_change_type_when_outlines_exist(self):
        from app.routers.projects import _check_story_type_immutability
        project_doc = {"outlines": [{"content": "something"}], "chapters": []}
        with pytest.raises(Exception):
            _check_story_type_immutability(project_doc, "flash_fiction", "short_story")

    def test_same_type_always_allowed(self):
        from app.routers.projects import _check_story_type_immutability
        project_doc = {"outlines": [{"content": "something"}], "chapters": []}
        _check_story_type_immutability(project_doc, "short_story", "short_story")


class TestImportRipple:
    """Dropping the long-form StoryType members must not break module import of
    the keeper modules that build member-keyed dicts at import time (Bindings
    5/6/7)."""
    def test_prompts_module_imports(self):
        import app.services.prompts as prompts
        importlib.reload(prompts)
        assert prompts is not None

    def test_canon_extraction_module_imports(self):
        import app.services.canon_extraction as canon_extraction
        importlib.reload(canon_extraction)
        assert canon_extraction is not None
