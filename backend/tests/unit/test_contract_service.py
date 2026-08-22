"""Tests for contract_service: generation, writer formatting, evaluator formatting."""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch


from app.services.contract_service import (
    format_contract_for_evaluator,
    format_contract_for_writer,
    generate_chapter_contract,
)


# ---------------------------------------------------------------------------
# Sample contract fixture
# ---------------------------------------------------------------------------

def _sample_contract() -> dict:
    """Return a valid ChapterContract dict for testing formatters."""
    return {
        "chapter_number": 5,
        "emotional_beats": [
            {
                "description": "Elena realizes she cannot trust her mentor",
                "character": "Elena",
                "intensity": "high",
            },
            {
                "description": "Ren feels guilt over withholding the truth",
                "character": "Ren",
                "intensity": "medium",
            },
        ],
        "plot_threads": [
            {
                "thread_name": "The Missing Artifact",
                "advancement": "Elena discovers a clue in the library",
                "status": "advance",
            },
            {
                "thread_name": "Ren's Secret",
                "advancement": "Ren's lie begins to unravel",
                "status": "complicate",
            },
        ],
        "foreshadowing_seeds": [
            {
                "element": "The cracked mirror in the hallway",
                "payoff_hint": "Mirrors shatter during the climax battle",
                "subtlety": "embedded",
            },
        ],
        "narrative_function": {
            "role": "rising_action",
            "arc_position": "Act 2A — complications deepen",
            "chapter_promise": "Elena's alliance with Ren is tested by mutual secrets",
        },
    }


# ---------------------------------------------------------------------------
# generate_chapter_contract
# ---------------------------------------------------------------------------

_SVC = "app.services.contract_service"


class TestGenerateChapterContract:

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_returns_contract_on_success(self, mock_mem, mock_cli_class):
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        contract_data = _sample_contract()
        mock_resp = MagicMock()
        mock_resp.is_error = False
        mock_resp.content = json.dumps(contract_data)

        mock_provider = MagicMock()
        mock_provider.chat.return_value = mock_resp
        mock_cli_class.return_value = mock_provider
        mock_cli_class.extract_json = MagicMock(return_value=contract_data)

        result = generate_chapter_contract(
            project_id="proj-1",
            outline_content="Elena confronts Ren about the stolen map.",
            chapter_number=5,
            genre="fantasy",
        )

        assert result is not None
        assert result["chapter_number"] == 5
        assert len(result["emotional_beats"]) == 2
        assert result["narrative_function"]["role"] == "rising_action"

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_returns_none_on_cli_error(self, mock_mem, mock_cli_class):
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        mock_resp = MagicMock()
        mock_resp.is_error = True
        mock_resp.content = "CLI error"

        mock_provider = MagicMock()
        mock_provider.chat.return_value = mock_resp
        mock_cli_class.return_value = mock_provider

        result = generate_chapter_contract(
            project_id="proj-1",
            outline_content="outline",
            chapter_number=1,
            genre="sci-fi",
        )

        assert result is None

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_returns_none_on_invalid_json(self, mock_mem, mock_cli_class):
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        mock_resp = MagicMock()
        mock_resp.is_error = False
        mock_resp.content = "not json"

        mock_provider = MagicMock()
        mock_provider.chat.return_value = mock_resp
        mock_cli_class.return_value = mock_provider
        mock_cli_class.extract_json = MagicMock(side_effect=ValueError("no JSON"))

        result = generate_chapter_contract(
            project_id="proj-1",
            outline_content="outline",
            chapter_number=1,
            genre="fantasy",
        )

        assert result is None

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_returns_none_on_validation_error(self, mock_mem, mock_cli_class):
        """If the LLM returns JSON that doesn't match ChapterContract schema."""
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        bad_data = {"chapter_number": 1}  # Missing required fields

        mock_resp = MagicMock()
        mock_resp.is_error = False
        mock_resp.content = json.dumps(bad_data)

        mock_provider = MagicMock()
        mock_provider.chat.return_value = mock_resp
        mock_cli_class.return_value = mock_provider
        mock_cli_class.extract_json = MagicMock(return_value=bad_data)

        result = generate_chapter_contract(
            project_id="proj-1",
            outline_content="outline",
            chapter_number=1,
            genre="fantasy",
        )

        assert result is None

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_includes_continuity_in_prompt(self, mock_mem, mock_cli_class):
        """Entities and foreshadowing should be passed to the prompt."""
        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Elena", "description": "The protagonist"},
        ]
        mock_mem.get_foreshadowing_registry.return_value = [
            {"element": "cracked mirror", "intended_resolution": "shatters in climax", "status": "open"},
        ]

        contract_data = _sample_contract()
        mock_resp = MagicMock()
        mock_resp.is_error = False
        mock_resp.content = json.dumps(contract_data)

        mock_provider = MagicMock()
        mock_provider.chat.return_value = mock_resp
        mock_cli_class.return_value = mock_provider
        mock_cli_class.extract_json = MagicMock(return_value=contract_data)

        result = generate_chapter_contract(
            project_id="proj-1",
            outline_content="outline",
            chapter_number=5,
            genre="fantasy",
        )

        assert result is not None
        # Verify the prompt passed to chat() includes continuity info
        call_args = mock_provider.chat.call_args
        # prompt may be passed as positional arg or keyword
        prompt = call_args[0][0] if call_args[0] else call_args.kwargs.get("prompt", "")
        assert "Elena" in prompt
        assert "cracked mirror" in prompt

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_uses_sonnet_model(self, mock_mem, mock_cli_class):
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []

        mock_resp = MagicMock()
        mock_resp.is_error = True
        mock_resp.content = "error"

        mock_provider = MagicMock()
        mock_provider.chat.return_value = mock_resp
        mock_cli_class.return_value = mock_provider

        generate_chapter_contract(
            project_id="proj-1",
            outline_content="outline",
            chapter_number=1,
            genre="fantasy",
        )

        mock_cli_class.assert_called_once_with(model="sonnet", effort="high", timeout=120)


# ---------------------------------------------------------------------------
# format_contract_for_writer
# ---------------------------------------------------------------------------

class TestFormatContractForWriter:

    def test_returns_empty_string_for_none(self):
        assert format_contract_for_writer(None) == ""

    def test_returns_empty_string_for_empty_dict(self):
        assert format_contract_for_writer({}) == ""

    def test_contains_contract_header(self):
        result = format_contract_for_writer(_sample_contract())
        assert "CHAPTER CONTRACT" in result

    def test_includes_emotional_beats(self):
        result = format_contract_for_writer(_sample_contract())
        assert "Emotional Beats" in result
        assert "Elena realizes she cannot trust her mentor" in result
        assert "HIGH" in result
        assert "(Elena)" in result

    def test_includes_plot_threads(self):
        result = format_contract_for_writer(_sample_contract())
        assert "Plot Threads" in result
        assert "The Missing Artifact" in result
        assert "ADVANCE" in result
        assert "COMPLICATE" in result

    def test_includes_foreshadowing_seeds(self):
        result = format_contract_for_writer(_sample_contract())
        assert "Foreshadowing Seeds" in result
        assert "cracked mirror" in result
        assert "EMBEDDED" in result

    def test_includes_narrative_function(self):
        result = format_contract_for_writer(_sample_contract())
        assert "Narrative Function" in result
        assert "rising_action" in result
        assert "Act 2A" in result
        assert "Elena's alliance with Ren" in result

    def test_handles_missing_character(self):
        contract = _sample_contract()
        contract["emotional_beats"][0]["character"] = None
        result = format_contract_for_writer(contract)
        assert "[HIGH]" in result
        assert "(None)" not in result

    def test_handles_empty_lists(self):
        contract = _sample_contract()
        contract["emotional_beats"] = []
        contract["plot_threads"] = []
        contract["foreshadowing_seeds"] = []
        result = format_contract_for_writer(contract)
        assert "CHAPTER CONTRACT" in result
        assert "Narrative Function" in result


# ---------------------------------------------------------------------------
# format_contract_for_evaluator
# ---------------------------------------------------------------------------

class TestFormatContractForEvaluator:

    def test_returns_empty_string_for_none(self):
        assert format_contract_for_evaluator(None, "craft") == ""

    def test_returns_empty_string_for_unknown_dimension(self):
        assert format_contract_for_evaluator(_sample_contract(), "unknown_dim") == ""

    def test_structure_tension_includes_correct_sections(self):
        result = format_contract_for_evaluator(_sample_contract(), "structure_tension")
        assert "CONTRACT CRITERIA" in result
        assert "Plot Threads" in result
        assert "Narrative Function" in result
        assert "Foreshadowing Seeds" in result
        # Should NOT include emotional beats
        assert "Emotional Beats" not in result

    def test_character_agency_includes_correct_sections(self):
        result = format_contract_for_evaluator(_sample_contract(), "character_agency")
        assert "Emotional Beats" in result
        assert "Plot Threads" in result
        assert "Narrative Function" not in result
        assert "Foreshadowing Seeds" not in result

    def test_voice_originality_includes_correct_sections(self):
        result = format_contract_for_evaluator(_sample_contract(), "voice_originality")
        assert "Emotional Beats" in result
        assert "Foreshadowing Seeds" in result
        assert "Plot Threads" not in result
        assert "Narrative Function" not in result

    def test_craft_includes_correct_sections(self):
        result = format_contract_for_evaluator(_sample_contract(), "craft")
        assert "Emotional Beats" in result
        assert "Narrative Function" in result
        assert "Plot Threads" not in result
        assert "Foreshadowing Seeds" not in result

    def test_genre_promise_includes_correct_sections(self):
        result = format_contract_for_evaluator(_sample_contract(), "genre_promise")
        assert "Narrative Function" in result
        assert "Plot Threads" in result
        assert "Foreshadowing Seeds" in result
        assert "Emotional Beats" not in result

    def test_includes_dimension_name_in_header(self):
        result = format_contract_for_evaluator(_sample_contract(), "craft")
        assert "Craft" in result

    def test_returns_empty_when_sections_empty(self):
        """If a contract has empty lists for the relevant sections."""
        contract = _sample_contract()
        contract["emotional_beats"] = []
        contract["narrative_function"] = None
        result = format_contract_for_evaluator(contract, "craft")
        # craft maps to emotional_beats + narrative_function, both empty
        assert result == ""
