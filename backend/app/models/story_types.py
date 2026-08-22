"""Story type classification with defaults and recalculation helpers."""
import math
from enum import Enum
from typing import Dict, Any, Tuple


class StoryType(str, Enum):
    FLASH_FICTION = "flash_fiction"
    SHORT_STORY = "short_story"


STORY_TYPE_DEFAULTS: Dict[StoryType, Dict[str, Any]] = {
    StoryType.FLASH_FICTION: {
        "word_count_min": 100,
        "word_count_max": 1000,
        "chapter_length_min": None,
        "chapter_length_max": None,
        "chapter_count_min": None,
        "chapter_count_max": None,
        "has_chapters": False,
    },
    StoryType.SHORT_STORY: {
        "word_count_min": 1000,
        "word_count_max": 15000,
        "chapter_length_min": None,
        "chapter_length_max": None,
        "chapter_count_min": None,
        "chapter_count_max": None,
        "has_chapters": False,
    },
}


def recalc_chapter_count(
    word_count_min: int,
    word_count_max: int,
    chapter_length_min: int,
    chapter_length_max: int,
) -> Tuple[int, int]:
    """Recalculate chapter count range from word count and chapter length."""
    count_min = math.ceil(word_count_min / chapter_length_max)
    count_max = math.floor(word_count_max / chapter_length_min)
    return count_min, count_max


def recalc_chapter_length(
    word_count_min: int,
    word_count_max: int,
    chapter_count_min: int,
    chapter_count_max: int,
) -> Tuple[int, int]:
    """Recalculate chapter length range from word count and chapter count."""
    length_min = math.ceil(word_count_min / chapter_count_max)
    length_max = math.floor(word_count_max / chapter_count_min)
    return length_min, length_max
