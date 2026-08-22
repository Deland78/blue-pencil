"""Tests for loosened StoryConcept model."""
import pytest
from app.models.concept import StoryConcept, StakesRung, CharacterModel


class TestStoryArcAsString:
    def test_accepts_freeform_string(self):
        concept = StoryConcept(
            concept="A wizard discovers time magic",
            story_arc="The story opens with discovery, spirals through consequences, and resolves in acceptance.",
            characters=[CharacterModel(name="Ren", role="Protagonist", bio="A quiet engineer", goals="Understand the gradient")],
        )
        assert isinstance(concept.story_arc, str)
        assert len(concept.story_arc) >= 50

    def test_rejects_short_arc(self):
        with pytest.raises(Exception):
            StoryConcept(
                concept="Test",
                story_arc="Too short",
                characters=[CharacterModel(name="X", role="P", bio="A character bio", goals="Some goals here")],
            )


class TestStoryTypeField:
    def test_accepts_story_type(self):
        concept = StoryConcept(
            concept="A wizard discovers time magic",
            story_arc="The story opens with discovery, spirals through consequences, and resolves in acceptance.",
            story_type="short_story",
            characters=[CharacterModel(name="Ren", role="Protagonist", bio="A quiet engineer", goals="Understand the gradient")],
        )
        assert concept.story_type == "short_story"

    def test_story_type_optional(self):
        concept = StoryConcept(
            concept="A wizard discovers time magic",
            story_arc="The story opens with discovery, spirals through consequences, and resolves in acceptance.",
            characters=[CharacterModel(name="Ren", role="Protagonist", bio="A quiet engineer", goals="Understand the gradient")],
        )
        assert concept.story_type is None


class TestTargetWordCount:
    def test_accepts_word_count_range(self):
        concept = StoryConcept(
            concept="A wizard discovers time magic",
            story_arc="The story opens with discovery, spirals through consequences, and resolves in acceptance.",
            target_word_count={"min": 3000, "max": 8000},
            characters=[CharacterModel(name="Ren", role="Protagonist", bio="A quiet engineer", goals="Understand the gradient")],
        )
        assert concept.target_word_count["min"] == 3000


class TestPlotRemoved:
    def test_no_plot_field(self):
        """PlotModel and plot field should not exist on StoryConcept."""
        assert not hasattr(StoryConcept.model_fields, "plot")


class TestSimplifiedStakes:
    def test_freeform_level(self):
        rung = StakesRung(level="existential", description="The gradient's existence threatens human agency")
        assert rung.level == "existential"

    def test_no_success_failure_split(self):
        assert "success_consequences" not in StakesRung.model_fields
        assert "failure_consequences" not in StakesRung.model_fields


class TestCharacterFlexibility:
    def test_single_character_allowed(self):
        concept = StoryConcept(
            concept="A solo journey",
            story_arc="One person walks through a changed world and finds what they left behind.",
            characters=[CharacterModel(name="Solo", role="Protagonist", bio="A wanderer on the road", goals="Find a way home")],
        )
        assert len(concept.characters) == 1

    def test_key_traits_optional(self):
        char = CharacterModel(name="Ren", role="Protagonist", bio="A quiet engineer", goals="Understand the gradient")
        assert char.key_traits is None or char.key_traits == []

    def test_up_to_ten_characters(self):
        chars = [CharacterModel(name=f"Char{i}", role="Supporting", bio=f"Character {i} bio text", goals=f"Goal {i} text") for i in range(10)]
        concept = StoryConcept(
            concept="An ensemble story",
            story_arc="Ten characters converge on a single event that changes everything they thought they knew.",
            characters=chars,
        )
        assert len(concept.characters) == 10


class TestEstimatedChapterCountOptional:
    def test_optional_for_short_stories(self):
        concept = StoryConcept(
            concept="A flash fiction piece",
            story_arc="A single moment of recognition that rewrites everything that came before it.",
            story_type="flash_fiction",
            characters=[CharacterModel(name="X", role="Protagonist", bio="A brief character", goals="One clear goal")],
        )
        assert concept.estimated_chapter_count is None
