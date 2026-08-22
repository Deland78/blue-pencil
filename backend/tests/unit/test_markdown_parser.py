"""
Unit tests for Markdown concept parser.
Tests parsing user-written Markdown into structured StoryConcept fields.
"""
import pytest

from app.services.markdown_parser import ConceptMarkdownParser


class TestConceptMarkdownParser:
    """Tests for ConceptMarkdownParser."""

    @pytest.fixture
    def parser(self):
        return ConceptMarkdownParser()

    def test_parse_concept_text(self, parser):
        """Should parse main concept text from markdown."""
        markdown = """# Story Concept

A young wizard discovers she is the last heir to a fallen kingdom and must reclaim it from a dark sorcerer.
"""
        result = parser.parse(markdown)
        assert "concept" in result
        assert "young wizard" in result["concept"]

    def test_parse_story_arc(self, parser):
        """Should parse story arc sections."""
        markdown = """# Story Concept

A fantasy epic about reclaiming a kingdom.

## Story Arc

### Act 1
The protagonist discovers her true heritage and receives prophecy of return.

### Act 2a
She gathers allies and begins rebuilding the kingdom's defenses.

### Act 2b
The dark sorcerer discovers her location and launches an assault.

### Act 3
Final battle and restoration of the kingdom with great sacrifice.
"""
        result = parser.parse(markdown)
        assert "story_arc" in result
        assert "act_1" in result["story_arc"]
        assert "heritage" in result["story_arc"]["act_1"]
        assert "act_2a" in result["story_arc"]
        assert "act_2b" in result["story_arc"]
        assert "act_3" in result["story_arc"]

    def test_parse_characters(self, parser):
        """Should parse character list from markdown."""
        markdown = """# Story Concept

A story about heroes.

## Characters

### Elara
- **Role**: Protagonist
- **Bio**: Young woman unaware of her magical heritage
- **Goals**: Restore her kingdom and defeat the dark sorcerer
- **Traits**: courageous, determined, compassionate

### Malachai
- **Role**: Antagonist
- **Bio**: Dark sorcerer who destroyed Elara's kingdom
- **Goals**: Eliminate the last heir and rule unchallenged
- **Traits**: ruthless, ambitious, powerful
"""
        result = parser.parse(markdown)
        assert "characters" in result
        assert len(result["characters"]) == 2
        assert result["characters"][0]["name"] == "Elara"
        assert result["characters"][0]["role"] == "Protagonist"
        assert "courageous" in result["characters"][0]["key_traits"]

    def test_parse_world_building(self, parser):
        """Should parse world building section."""
        markdown = """# Story Concept

A fantasy story.

## World Building

A medieval fantasy realm where magic flows through royal bloodlines.

### Core Rules
- Magic is inherited through royal blood
- Dark magic corrupts the user over time

### Society and Culture
Feudal society with strong traditions of honor and duty.

### Power Structure
Noble houses vie for influence under the shadow of the sorcerer's rule.
"""
        result = parser.parse(markdown)
        assert "world_building" in result
        assert "medieval fantasy" in result["world_building"]["description"]
        assert len(result["world_building"]["core_rules"]) == 2
        assert "society_and_culture" in result["world_building"]

    def test_parse_plot_structure(self, parser):
        """Should parse plot structure section."""
        markdown = """# Story Concept

An epic adventure.

## Plot

### Setup
Elara lives as a commoner, unaware of her heritage.

### Conflict
She must gather allies and reclaim her kingdom while hunted.

### Climax
Final confrontation with Malachai at the ruined palace.

### Resolution
Kingdom restored but at great personal cost.
"""
        result = parser.parse(markdown)
        assert "plot" in result
        assert "setup" in result["plot"]
        assert "conflict" in result["plot"]
        assert "climax" in result["plot"]
        assert "resolution" in result["plot"]

    def test_parse_estimated_chapter_count(self, parser):
        """Should parse chapter count from markdown."""
        markdown = """# Story Concept

A long story.

## Details

- **Estimated Chapters**: 24
"""
        result = parser.parse(markdown)
        assert "estimated_chapter_count" in result
        assert result["estimated_chapter_count"] == 24

    def test_handles_missing_sections(self, parser):
        """Should handle missing optional sections gracefully."""
        markdown = """# Story Concept

Just a simple concept with no structured sections.
"""
        result = parser.parse(markdown)
        assert "concept" in result
        # Optional sections should be None or empty
        assert result.get("story_arc") is None or result.get("story_arc") == {}
        assert result.get("characters") is None or result.get("characters") == []

    def test_parse_core_concept_elements(self, parser):
        """Should parse core concept thematic elements."""
        markdown = """# Story Concept

A tale of redemption and sacrifice.

## Core Concept

### Thematic Question
Can one person restore what was lost through courage and sacrifice?

### Core Promise
An epic journey of self-discovery and redemption awaits.

### Central Conflict
A young heir must reclaim a fallen kingdom from a dark sorcerer.
"""
        result = parser.parse(markdown)
        assert "core_concept" in result
        assert "thematic_question" in result["core_concept"]
        assert "courage" in result["core_concept"]["thematic_question"]

    def test_parse_ending_type(self, parser):
        """Should parse ending type."""
        markdown = """# Story Concept

A bittersweet tale.

## Ending

Bittersweet triumph with costs acknowledged, closed loop with hint of future.
"""
        result = parser.parse(markdown)
        assert "ending_type" in result
        assert "Bittersweet" in result["ending_type"]

    def test_empty_markdown_returns_empty_result(self, parser):
        """Should return empty dict for empty input."""
        result = parser.parse("")
        assert result == {} or result.get("concept") == ""

    def test_preserves_formatting_in_content(self, parser):
        """Should preserve paragraph breaks in content."""
        markdown = """# Story Concept

First paragraph about the story.

Second paragraph with more details.

Third paragraph concluding the concept.
"""
        result = parser.parse(markdown)
        assert "concept" in result
        # Content should preserve multiple paragraphs
        assert "First paragraph" in result["concept"]
        assert "Second paragraph" in result["concept"]


class TestMarkdownParserEdgeCases:
    """Edge case tests for the parser."""

    @pytest.fixture
    def parser(self):
        return ConceptMarkdownParser()

    def test_handles_malformed_character_section(self, parser):
        """Should handle characters without proper formatting."""
        markdown = """# Story Concept

A story.

## Characters

Just some text about characters without proper structure.
"""
        result = parser.parse(markdown)
        # Should not crash, may return empty characters list
        assert "characters" in result or result.get("characters") is None

    def test_handles_mixed_heading_levels(self, parser):
        """Should handle inconsistent heading levels."""
        markdown = """# Story Concept

Main concept.

#### Story Arc
Some arc info.

## Characters
Some character info.
"""
        # Should not crash
        result = parser.parse(markdown)
        assert isinstance(result, dict)

    def test_handles_unicode_content(self, parser):
        """Should handle unicode characters in content."""
        markdown = """# Story Concept

A tale of the dragon Fáfnir and the hero Sigurd.

## Characters

### Sigurd
- **Role**: Protagonist
- **Bio**: Norse hero who slays the dragon
"""
        result = parser.parse(markdown)
        assert "Fáfnir" in result.get("concept", "")
