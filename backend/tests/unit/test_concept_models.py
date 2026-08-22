"""
Unit tests for concept Pydantic models.
Tests validation rules for story concepts.
"""
import pytest
from pydantic import ValidationError

from app.models.concept import (
    CharacterModel,
    ChapterBreakdownItem,
    StoryConcept,
)


class TestCharacterModel:
    """Tests for CharacterModel validation."""

    def test_valid_character(self):
        """Test creating a valid character."""
        character = CharacterModel(
            name="Alice",
            role="Protagonist",
            bio="A young wizard with mysterious powers",
            goals="Restore her fallen kingdom",
            key_traits=["brave", "intelligent", "determined"]
        )
        assert character.name == "Alice"
        assert character.role == "Protagonist"

    def test_character_missing_name(self):
        """Test that missing name raises validation error."""
        with pytest.raises(ValidationError) as exc_info:
            CharacterModel(
                role="Protagonist",
                bio="A young wizard",
                goals="Restore kingdom",
                key_traits=["brave"]
            )
        assert "name" in str(exc_info.value).lower()

    def test_character_empty_bio(self):
        """Test that bio must have minimum length."""
        with pytest.raises(ValidationError):
            CharacterModel(
                name="Alice",
                role="Protagonist",
                bio="Short",
                goals="Restore kingdom and save the world",
                key_traits=["brave"]
            )

    def test_character_key_traits_optional(self):
        """Test that key_traits is optional (can be omitted)."""
        character = CharacterModel(
            name="Alice",
            role="Protagonist",
            bio="A young wizard with mysterious powers",
            goals="Restore her fallen kingdom",
        )
        assert character.key_traits is None


class TestChapterBreakdownItem:
    """Tests for ChapterBreakdownItem validation."""

    def test_valid_chapter_breakdown(self):
        """Test creating a valid chapter breakdown item."""
        chapter = ChapterBreakdownItem(
            chapter_range="1-2",
            title="The Discovery",
            description="Introduction to the protagonist and her world"
        )
        assert chapter.chapter_range == "1-2"
        assert chapter.title == "The Discovery"

    def test_chapter_breakdown_short_description(self):
        """Test that description must meet minimum length."""
        with pytest.raises(ValidationError):
            ChapterBreakdownItem(
                chapter_range="1-2",
                title="Title",
                description="Short"
            )


class TestStoryConcept:
    """Tests for complete StoryConcept validation."""

    @pytest.fixture
    def valid_concept_data(self):
        """Valid concept data for testing."""
        return {
            "concept": "A young wizard discovers she's the last heir to a fallen kingdom and must restore it.",
            "story_arc": "Elara discovers her royal heritage when a dying messenger arrives at her village. She gathers unlikely allies and trains to wield her bloodline magic while evading the sorcerer's hunters. As her forces grow, Malachai launches a devastating assault that forces her to confront him alone. The final battle restores the kingdom but costs her dearly.",
            "estimated_chapter_count": 24,
            "chapter_breakdown": [
                {
                    "chapter_range": "1-2",
                    "title": "The Discovery",
                    "description": "Introduction to protagonist's ordinary life"
                },
                {
                    "chapter_range": "3-5",
                    "title": "The Prophecy",
                    "description": "Ancient prophecy revealed and inciting incident"
                },
                {
                    "chapter_range": "6-24",
                    "title": "The Journey",
                    "description": "Rising action and final battles"
                }
            ],
            "characters": [
                {
                    "name": "Elara",
                    "role": "Protagonist",
                    "bio": "Young woman unaware of her magical heritage",
                    "goals": "Restore her kingdom and defeat the dark sorcerer",
                    "key_traits": ["courageous", "determined"]
                },
                {
                    "name": "Malachai",
                    "role": "Antagonist",
                    "bio": "Dark sorcerer who destroyed the kingdom",
                    "goals": "Eliminate the last heir and rule unchallenged",
                    "key_traits": ["ruthless", "powerful"]
                },
                {
                    "name": "Kael",
                    "role": "Supporting",
                    "bio": "Mysterious rogue who befriends Elara",
                    "goals": "Seek redemption through helping Elara",
                    "key_traits": ["witty", "loyal"]
                }
            ]
        }

    def test_valid_concept(self, valid_concept_data):
        """Test creating a valid complete concept."""
        concept = StoryConcept(**valid_concept_data)
        assert concept.estimated_chapter_count == 24
        assert len(concept.characters) == 3
        assert len(concept.chapter_breakdown) == 3

    def test_concept_short_concept_text(self, valid_concept_data):
        """Test that shorter concept text is accepted."""
        valid_concept_data["concept"] = "Too short"
        concept = StoryConcept(**valid_concept_data)
        assert concept.concept == "Too short"

    def test_concept_empty_string_rejected(self, valid_concept_data):
        """Test that empty concept text is rejected by min_length=1."""
        valid_concept_data["concept"] = ""
        with pytest.raises(ValidationError):
            StoryConcept(**valid_concept_data)

    def test_concept_invalid_chapter_count(self, valid_concept_data):
        """Test that chapter count must be within range (1-100) when provided."""
        valid_concept_data["estimated_chapter_count"] = 0
        with pytest.raises(ValidationError):
            StoryConcept(**valid_concept_data)

        valid_concept_data["estimated_chapter_count"] = 150
        with pytest.raises(ValidationError):
            StoryConcept(**valid_concept_data)

    def test_concept_chapter_breakdown_is_optional(self, valid_concept_data):
        """Test that chapter_breakdown is optional (can be None or omitted)."""
        # chapter_breakdown can be None
        valid_concept_data["chapter_breakdown"] = None
        concept = StoryConcept(**valid_concept_data)
        assert concept.chapter_breakdown is None

        # chapter_breakdown can also have fewer than 3 items (no min_length constraint)
        valid_concept_data["chapter_breakdown"] = [{"chapter_range": "1-2", "title": "Test", "description": "Test chapter description"}]
        concept = StoryConcept(**valid_concept_data)
        assert len(concept.chapter_breakdown) == 1

    def test_concept_insufficient_characters(self, valid_concept_data):
        """Test that minimum 1 character is required (empty list is rejected)."""
        valid_concept_data["characters"] = []
        with pytest.raises(ValidationError):
            StoryConcept(**valid_concept_data)

    def test_concept_too_many_characters(self, valid_concept_data):
        """Test that maximum 10 characters are allowed."""
        # Add characters to exceed limit of 10
        extra_chars = [
            {
                "name": f"Extra{i}",
                "role": "Supporting",
                "bio": "Extra character for testing purposes",
                "goals": "Test goal for this character",
                "key_traits": ["test"]
            }
            for i in range(8)  # 3 existing + 8 = 11, exceeds max of 10
        ]
        valid_concept_data["characters"].extend(extra_chars)
        with pytest.raises(ValidationError):
            StoryConcept(**valid_concept_data)

    def test_concept_duplicate_character_names(self, valid_concept_data):
        """Test that character names must be unique."""
        valid_concept_data["characters"][2]["name"] = "Elara"  # Same as first character
        with pytest.raises(ValidationError) as exc_info:
            StoryConcept(**valid_concept_data)
        assert "unique" in str(exc_info.value).lower()

    def test_concept_missing_characters(self, valid_concept_data):
        """Test that characters field is required."""
        del valid_concept_data["characters"]
        with pytest.raises(ValidationError):
            StoryConcept(**valid_concept_data)

    def test_concept_missing_story_arc(self, valid_concept_data):
        """Test that story_arc field is required."""
        del valid_concept_data["story_arc"]
        with pytest.raises(ValidationError):
            StoryConcept(**valid_concept_data)

    def test_concept_edge_case_min_chapters(self, valid_concept_data):
        """Test edge case: minimum allowed chapter count."""
        valid_concept_data["estimated_chapter_count"] = 1
        concept = StoryConcept(**valid_concept_data)
        assert concept.estimated_chapter_count == 1

    def test_concept_edge_case_max_chapters(self, valid_concept_data):
        """Test edge case: maximum allowed chapter count."""
        valid_concept_data["estimated_chapter_count"] = 100
        concept = StoryConcept(**valid_concept_data)
        assert concept.estimated_chapter_count == 100

    def test_concept_json_serialization(self, valid_concept_data):
        """Test that concept can be serialized to JSON."""
        concept = StoryConcept(**valid_concept_data)
        json_dict = concept.model_dump()
        assert json_dict["estimated_chapter_count"] == 24
        assert len(json_dict["characters"]) == 3

    def test_concept_schema_example(self):
        """Test that the example in the schema is valid."""
        example = StoryConcept.Config.json_schema_extra["example"]
        concept = StoryConcept(**example)
        assert concept.estimated_chapter_count == 24
        assert len(concept.characters) == 3


class TestRelaxedConstraints:
    def test_estimated_chapter_count_allows_1(self):
        """Flash fiction sets estimated_chapter_count to 1."""
        concept = StoryConcept(
            concept="A flash fiction piece about a single moment of truth.",
            story_arc="A moment of stillness before the storm gives way to a shift that changes everything the protagonist knew.",
            estimated_chapter_count=1,
            characters=[
                CharacterModel(
                    name="Maya", role="Protagonist",
                    bio="A woman standing at a crossroads in her life",
                    goals="To make a decision she can live with",
                    key_traits=["resolute", "conflicted", "brave"],
                ),
            ],
        )
        assert concept.estimated_chapter_count == 1

    def test_estimated_chapter_count_optional(self):
        """estimated_chapter_count can be omitted entirely for short forms."""
        concept = StoryConcept(
            concept="A flash fiction piece about a single moment of truth.",
            story_arc="A moment of stillness before the storm gives way to a shift that changes everything the protagonist knew.",
            characters=[
                CharacterModel(
                    name="Maya", role="Protagonist",
                    bio="A woman standing at a crossroads in her life",
                    goals="To make a decision she can live with",
                ),
            ],
        )
        assert concept.estimated_chapter_count is None

    def test_single_character_allowed(self):
        """Flash fiction can have just 1 character."""
        concept = StoryConcept(
            concept="A flash fiction piece.",
            story_arc="A single moment of recognition that rewrites everything that came before it in a new light.",
            characters=[
                CharacterModel(
                    name="Maya", role="Protagonist",
                    bio="A woman facing a pivotal moment",
                    goals="To find meaning in a single instant",
                    key_traits=["brave"],
                ),
            ],
        )
        assert len(concept.characters) == 1
