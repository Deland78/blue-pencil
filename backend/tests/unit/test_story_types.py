"""Tests for StoryType enum, defaults table, and recalculation helpers."""
import math
from app.models.story_types import StoryType, STORY_TYPE_DEFAULTS, recalc_chapter_count, recalc_chapter_length


class TestStoryTypeEnum:
    def test_only_short_forms_exist(self):
        assert StoryType.FLASH_FICTION.value == "flash_fiction"
        assert StoryType.SHORT_STORY.value == "short_story"
        assert {st.value for st in StoryType} == {"flash_fiction", "short_story"}

    def test_defaults_table_has_all_types(self):
        for st in StoryType:
            assert st in STORY_TYPE_DEFAULTS

    def test_non_chapter_types_have_no_chapter_defaults(self):
        for st in (StoryType.FLASH_FICTION, StoryType.SHORT_STORY):
            d = STORY_TYPE_DEFAULTS[st]
            assert d["has_chapters"] is False
            assert d["chapter_length_min"] is None
            assert d["chapter_length_max"] is None
            assert d["chapter_count_min"] is None
            assert d["chapter_count_max"] is None

    def test_word_count_ranges_are_valid(self):
        for st in StoryType:
            d = STORY_TYPE_DEFAULTS[st]
            assert d["word_count_min"] < d["word_count_max"]


class TestRecalcChapterCount:
    def test_novel_defaults(self):
        mn, mx = recalc_chapter_count(60000, 100000, 3000, 5000)
        assert mn == math.ceil(60000 / 5000)   # 12
        assert mx == math.floor(100000 / 3000)  # 33

    def test_recalc_count_from_length(self):
        mn, mx = recalc_chapter_count(20000, 40000, 2500, 4000)
        assert mn == math.ceil(20000 / 4000)   # 5
        assert mx == math.floor(40000 / 2500)  # 16


class TestRecalcChapterLength:
    def test_novel_defaults(self):
        mn, mx = recalc_chapter_length(60000, 100000, 12, 33)
        assert mn == math.ceil(60000 / 33)     # 1819
        assert mx == math.floor(100000 / 12)   # 8333

    def test_recalc_length_from_count(self):
        mn, mx = recalc_chapter_length(20000, 40000, 5, 16)
        assert mn == math.ceil(20000 / 16)    # 1250
        assert mx == math.floor(40000 / 5)    # 8000
