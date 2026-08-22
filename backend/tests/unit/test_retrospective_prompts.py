"""Tests for retrospective evaluator prompts."""


class TestRetrospectiveDimensions:
    def test_has_five_dimensions(self):
        from app.services.retrospective_prompts import RETROSPECTIVE_DIMENSIONS

        assert len(RETROSPECTIVE_DIMENSIONS) == 5

    def test_dimension_keys(self):
        from app.services.retrospective_prompts import RETROSPECTIVE_DIMENSIONS

        expected = {
            "emotional_trajectory",
            "seed_viability",
            "character_coherence",
            "pacing_rhythm",
            "thematic_consistency",
        }
        assert set(RETROSPECTIVE_DIMENSIONS.keys()) == expected

    def test_each_dimension_has_required_fields(self):
        from app.services.retrospective_prompts import RETROSPECTIVE_DIMENSIONS

        for key, dim in RETROSPECTIVE_DIMENSIONS.items():
            assert "name" in dim, f"{key} missing 'name'"
            assert "question" in dim, f"{key} missing 'question'"
            assert "guidance" in dim, f"{key} missing 'guidance'"


class TestRetrospectiveSystemPrompt:
    def test_contains_all_five_dimensions(self):
        from app.services.retrospective_prompts import (
            RETROSPECTIVE_DIMENSIONS,
            retrospective_system_prompt,
        )

        prompt = retrospective_system_prompt()
        for key, dim in RETROSPECTIVE_DIMENSIONS.items():
            assert dim["name"] in prompt, f"Missing dimension name: {dim['name']}"

    def test_requires_json_output(self):
        from app.services.retrospective_prompts import retrospective_system_prompt

        prompt = retrospective_system_prompt()
        assert "JSON" in prompt

    def test_mentions_scoring_scale(self):
        from app.services.retrospective_prompts import retrospective_system_prompt

        prompt = retrospective_system_prompt()
        assert "1" in prompt and "10" in prompt

    def test_mentions_trend_values(self):
        from app.services.retrospective_prompts import retrospective_system_prompt

        prompt = retrospective_system_prompt()
        for trend in ("rising", "falling", "flat", "oscillating"):
            assert trend in prompt


class TestRetrospectiveUserPrompt:
    def test_includes_chapter_range(self):
        from app.services.retrospective_prompts import retrospective_user_prompt

        prompt = retrospective_user_prompt(
            chapter_range=[1, 3],
            rolling_summary="Ch 1: something happened.\nCh 2: more things.\nCh 3: climax.",
            entity_registry="",
            foreshadowing="",
            character_moments="",
        )
        assert "1" in prompt and "3" in prompt

    def test_includes_rolling_summary(self):
        from app.services.retrospective_prompts import retrospective_user_prompt

        prompt = retrospective_user_prompt(
            chapter_range=[1, 3],
            rolling_summary="The hero embarked on a quest.",
            entity_registry="",
            foreshadowing="",
            character_moments="",
        )
        assert "The hero embarked on a quest." in prompt

    def test_includes_entity_registry(self):
        from app.services.retrospective_prompts import retrospective_user_prompt

        prompt = retrospective_user_prompt(
            chapter_range=[4, 6],
            rolling_summary="summary",
            entity_registry="- Alice: protagonist, brave\n- Bob: antagonist, cunning",
            foreshadowing="",
            character_moments="",
        )
        assert "Alice" in prompt
        assert "Bob" in prompt

    def test_includes_foreshadowing(self):
        from app.services.retrospective_prompts import retrospective_user_prompt

        prompt = retrospective_user_prompt(
            chapter_range=[1, 3],
            rolling_summary="summary",
            entity_registry="",
            foreshadowing="- The broken sword (planted ch 1, intended: reforging)",
            character_moments="",
        )
        assert "broken sword" in prompt

    def test_includes_character_moments(self):
        from app.services.retrospective_prompts import retrospective_user_prompt

        prompt = retrospective_user_prompt(
            chapter_range=[1, 3],
            rolling_summary="summary",
            entity_registry="",
            foreshadowing="",
            character_moments="- Ch 2: Alice chose to confront the dragon (decision)",
        )
        assert "Alice chose to confront the dragon" in prompt

    def test_handles_empty_context(self):
        from app.services.retrospective_prompts import retrospective_user_prompt

        prompt = retrospective_user_prompt(
            chapter_range=[1, 3],
            rolling_summary="",
            entity_registry="",
            foreshadowing="",
            character_moments="",
        )
        # Should still produce a prompt without errors
        assert isinstance(prompt, str)
        assert len(prompt) > 0

    def test_all_context_sections_present(self):
        from app.services.retrospective_prompts import retrospective_user_prompt

        prompt = retrospective_user_prompt(
            chapter_range=[1, 3],
            rolling_summary="summary text",
            entity_registry="entity text",
            foreshadowing="foreshadowing text",
            character_moments="moment text",
        )
        # All four context sections should appear
        assert "summary text" in prompt
        assert "entity text" in prompt
        assert "foreshadowing text" in prompt
        assert "moment text" in prompt
