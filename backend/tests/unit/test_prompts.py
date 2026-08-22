"""Tests for prompt template rendering."""

from app.services.prompts import (
    contract_generation_prompt,
    canon_extraction_prompt,
)


# ── Canon extraction prompt (Phase 3, Task 4 — §5b) ───────────────
# The legacy continuity_extraction_prompt was deleted with the bible-append
# path; canon_extraction_prompt replaces it (one prompt, all source kinds).


def test_canon_extraction_prompt_includes_source_and_ref():
    prompt = canon_extraction_prompt(
        source_text="Mina Park keeps a photo of her daughter.",
        source_ref="chapter:4",
        existing_entities=[],
    )
    assert "Mina Park keeps a photo of her daughter." in prompt
    assert "chapter:4" in prompt
    # facts JSON contract present
    assert '"facts"' in prompt
    assert "verbatim" in prompt.lower()


def test_canon_extraction_prompt_lists_known_entities():
    prompt = canon_extraction_prompt(
        source_text="text",
        source_ref="concept:1",
        existing_entities=["Mina Park", "The Kill Switch"],
    )
    assert "Mina Park" in prompt
    assert "The Kill Switch" in prompt


def test_canon_extraction_prompt_handles_no_entities():
    prompt = canon_extraction_prompt(
        source_text="text",
        source_ref="concept:1",
        existing_entities=[],
    )
    assert "(none yet)" in prompt


# ── Contract generation prompt ──────────────────────────────────


class TestContractGenerationPrompt:
    """Tests for the contract_generation_prompt function."""

    _OUTLINE = (
        "Chapter 5: Elena confronts Ren about the stolen map. "
        "Tension escalates as Ren reveals the map was a decoy. "
        "Elena realizes the true artifact is hidden in the library."
    )

    def test_includes_outline_content(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        assert "Elena confronts Ren" in prompt
        assert "stolen map" in prompt

    def test_includes_chapter_number(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        assert "Chapter 5" in prompt

    def test_includes_continuity_brief(self):
        brief = "Entity: Elena — last seen in the marketplace. Foreshadowing: cracked mirror (open)."
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
            continuity_brief=brief,
        )
        assert "Elena — last seen in the marketplace" in prompt
        assert "cracked mirror" in prompt
        assert "CONTINUITY" in prompt

    def test_handles_empty_continuity(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
            continuity_brief="",
        )
        assert "CONTINUITY" not in prompt
        # Should still be a valid prompt
        assert "emotional_beats" in prompt

    def test_requests_json_output(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        assert "JSON" in prompt or "json" in prompt

    def test_mentions_all_contract_fields(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        assert "emotional_beats" in prompt
        assert "plot_threads" in prompt
        assert "foreshadowing_seeds" in prompt
        assert "narrative_function" in prompt
        assert "chapter_promise" in prompt

    def test_mentions_intensity_levels(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        for level in ("low", "medium", "high"):
            assert level in prompt

    def test_mentions_status_values(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        for status in ("advance", "complicate", "resolve", "introduce"):
            assert status in prompt

    def test_mentions_subtlety_values(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        for subtlety in ("overt", "embedded", "thematic"):
            assert subtlety in prompt

    def test_mentions_role_values(self):
        prompt = contract_generation_prompt(
            outline_content=self._OUTLINE,
            chapter_number=5,
        )
        for role in ("setup", "rising_action", "midpoint", "climax", "resolution"):
            assert role in prompt
