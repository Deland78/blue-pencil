"""Tests for retrospective service."""
import json
from unittest.mock import patch, MagicMock

_SVC = "app.services.retrospective_service"


class TestShouldRunRetrospective:
    def test_triggers_at_interval_3(self):
        from app.services.retrospective_service import should_run_retrospective

        assert should_run_retrospective(3) is True
        assert should_run_retrospective(6) is True
        assert should_run_retrospective(9) is True

    def test_does_not_trigger_between_intervals(self):
        from app.services.retrospective_service import should_run_retrospective

        assert should_run_retrospective(1) is False
        assert should_run_retrospective(2) is False
        assert should_run_retrospective(4) is False
        assert should_run_retrospective(5) is False

    def test_zero_does_not_trigger(self):
        from app.services.retrospective_service import should_run_retrospective

        assert should_run_retrospective(0) is False

    def test_custom_interval(self):
        from app.services.retrospective_service import should_run_retrospective

        assert should_run_retrospective(5, interval=5) is True
        assert should_run_retrospective(10, interval=5) is True
        assert should_run_retrospective(3, interval=5) is False

    def test_negative_does_not_trigger(self):
        from app.services.retrospective_service import should_run_retrospective

        assert should_run_retrospective(-3) is False


class TestRunRetrospective:
    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_successful_retrospective(self, mock_mem, MockProvider):
        from app.services.retrospective_service import run_retrospective

        # Set up memory service mocks
        mock_mem.get_rolling_summary.return_value = "Ch 1: Hero sets out.\nCh 2: Battle.\nCh 3: Victory."
        mock_mem.get_entity_registry.return_value = [
            {"entity_name": "Alice", "role": "protagonist"},
        ]
        mock_mem.get_foreshadowing_registry.return_value = [
            {"element": "The sword", "chapter_planted": 1,
             "intended_resolution": "reforging", "status": "open"},
        ]
        mock_mem.get_character_moments.return_value = [
            {"character": "Alice", "chapter": 2, "moment_type": "decision",
             "description": "Chose to fight"},
        ]

        # Set up CLI response
        cli_response = MagicMock()
        cli_response.is_error = False
        cli_response.content = json.dumps({
            "scores": [
                {
                    "dimension": "emotional_trajectory",
                    "score": 8.0,
                    "trend": "rising",
                    "finding": "Good emotional escalation.",
                    "recommendation": "Continue building.",
                },
                {
                    "dimension": "seed_viability",
                    "score": 6.5,
                    "trend": "flat",
                    "finding": "Sword seed planted but not nurtured.",
                    "recommendation": "Reference the sword in chapter 4.",
                },
                {
                    "dimension": "character_coherence",
                    "score": 7.0,
                    "trend": "rising",
                    "finding": "Alice is consistent.",
                    "recommendation": "Deepen inner conflict.",
                },
                {
                    "dimension": "pacing_rhythm",
                    "score": 5.5,
                    "trend": "flat",
                    "finding": "All chapters same intensity.",
                    "recommendation": "Add a quieter chapter.",
                },
                {
                    "dimension": "thematic_consistency",
                    "score": 7.5,
                    "trend": "rising",
                    "finding": "Themes shown through action.",
                    "recommendation": "Explore theme in subplots.",
                },
            ],
            "overall_assessment": "Solid start with room for growth.",
            "top_recommendations": [
                "Nurture the sword foreshadowing",
                "Vary pacing between chapters",
                "Deepen Alice's inner conflict",
            ],
        })
        cli_response.input_tokens = 5000
        cli_response.output_tokens = 800
        cli_response.total_cost_usd = 0.15
        cli_response.cost_for_totals.return_value = 0.15  # models the real accessor

        mock_provider = MockProvider.return_value
        mock_provider.chat.return_value = cli_response

        # extract_json is a static method; when we mock the class we need
        # to wire it to return the parsed dict from the JSON content
        response_data = json.loads(cli_response.content)
        MockProvider.extract_json.return_value = response_data

        result = run_retrospective(project_id="proj1", chapter_range=[1, 3])

        assert result is not None
        assert result.chapter_range == [1, 3]
        assert len(result.scores) == 5
        assert result.overall_assessment == "Solid start with room for growth."
        assert len(result.top_recommendations) == 3
        assert result.input_tokens == 5000
        assert result.output_tokens == 800
        assert result.cost_usd == 0.15

        # Verify memory service was called correctly
        mock_mem.get_rolling_summary.assert_called_once_with("proj1", current_chapter=3)
        mock_mem.get_entity_registry.assert_called_once_with("proj1")
        mock_mem.get_foreshadowing_registry.assert_called_once_with("proj1")
        mock_mem.get_character_moments.assert_called_once_with(
            "proj1", chapter_min=1, chapter_max=3
        )

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_returns_none_on_cli_error(self, mock_mem, MockProvider):
        from app.services.retrospective_service import run_retrospective

        mock_mem.get_rolling_summary.return_value = ""
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []
        mock_mem.get_character_moments.return_value = []

        cli_response = MagicMock()
        cli_response.is_error = True
        cli_response.content = "CLI timed out"

        mock_provider = MockProvider.return_value
        mock_provider.chat.return_value = cli_response

        result = run_retrospective(project_id="proj1", chapter_range=[1, 3])
        assert result is None

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_returns_none_on_invalid_json(self, mock_mem, MockProvider):
        from app.services.retrospective_service import run_retrospective

        mock_mem.get_rolling_summary.return_value = ""
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []
        mock_mem.get_character_moments.return_value = []

        cli_response = MagicMock()
        cli_response.is_error = False
        cli_response.content = "This is not valid JSON at all"

        mock_provider = MockProvider.return_value
        mock_provider.chat.return_value = cli_response
        MockProvider.extract_json.side_effect = ValueError("No valid JSON found")

        result = run_retrospective(project_id="proj1", chapter_range=[1, 3])
        assert result is None

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_returns_none_on_exception(self, mock_mem, MockProvider):
        from app.services.retrospective_service import run_retrospective

        mock_mem.get_rolling_summary.side_effect = Exception("DB down")

        result = run_retrospective(project_id="proj1", chapter_range=[1, 3])
        assert result is None

    @patch(f"{_SVC}.get_provider")
    @patch(f"{_SVC}.memory_service")
    def test_uses_opus_model(self, mock_mem, MockProvider):
        from app.services.retrospective_service import run_retrospective

        mock_mem.get_rolling_summary.return_value = ""
        mock_mem.get_entity_registry.return_value = []
        mock_mem.get_foreshadowing_registry.return_value = []
        mock_mem.get_character_moments.return_value = []

        cli_response = MagicMock()
        cli_response.is_error = True
        cli_response.content = "error"
        MockProvider.return_value.chat.return_value = cli_response

        run_retrospective(project_id="proj1", chapter_range=[1, 3])

        MockProvider.assert_called_once_with(model="opus", effort="high")


class TestGetLatestRetrospective:
    def test_returns_last_retrospective(self):
        from app.services.retrospective_service import get_latest_retrospective

        project = {
            "retrospectives": [
                {"chapter_range": [1, 3], "scores": [], "overall_assessment": "first"},
                {"chapter_range": [4, 6], "scores": [], "overall_assessment": "second"},
            ]
        }
        result = get_latest_retrospective(project)
        assert result is not None
        assert result.chapter_range == [4, 6]
        assert result.overall_assessment == "second"

    def test_returns_none_when_no_retrospectives(self):
        from app.services.retrospective_service import get_latest_retrospective

        assert get_latest_retrospective({}) is None
        assert get_latest_retrospective({"retrospectives": []}) is None

    def test_returns_none_on_invalid_data(self):
        from app.services.retrospective_service import get_latest_retrospective

        project = {"retrospectives": [{"chapter_range": "invalid"}]}
        assert get_latest_retrospective(project) is None


class TestFormatRetrospectiveForWriter:
    def test_formats_findings(self):
        from app.models.retrospective import RetrospectiveResult, TrajectoryScore
        from app.services.retrospective_service import format_retrospective_for_writer

        result = RetrospectiveResult(
            chapter_range=[1, 3],
            scores=[
                TrajectoryScore(
                    dimension="emotional_trajectory", score=8.0, trend="rising",
                    finding="Good escalation.", recommendation="Keep building.",
                ),
                TrajectoryScore(
                    dimension="seed_viability", score=5.0, trend="flat",
                    finding="Seeds neglected.", recommendation="Nurture the sword.",
                ),
            ],
            overall_assessment="Mixed results.",
            top_recommendations=["Nurture seeds"],
        )

        text = format_retrospective_for_writer(result)

        assert "RETROSPECTIVE" in text
        assert "emotional_trajectory" in text
        assert "seed_viability" in text
        # Low-scoring dimensions should be emphasized
        assert "PRIORITY" in text or "priority" in text.lower()
        assert "Seeds neglected" in text

    def test_returns_empty_for_none(self):
        from app.services.retrospective_service import format_retrospective_for_writer

        assert format_retrospective_for_writer(None) == ""

    def test_highlights_below_threshold_dimensions(self):
        from app.models.retrospective import RetrospectiveResult, TrajectoryScore
        from app.services.retrospective_service import format_retrospective_for_writer

        result = RetrospectiveResult(
            chapter_range=[1, 3],
            scores=[
                TrajectoryScore(
                    dimension="pacing_rhythm", score=4.0, trend="flat",
                    finding="Monotonous pacing.", recommendation="Vary intensity.",
                ),
                TrajectoryScore(
                    dimension="character_coherence", score=9.0, trend="rising",
                    finding="Excellent consistency.", recommendation="Maintain.",
                ),
            ],
        )

        text = format_retrospective_for_writer(result)
        # pacing_rhythm (4.0 < 7.0) should be flagged as priority
        assert "pacing_rhythm" in text
        # Both dimensions should appear
        assert "character_coherence" in text

    def test_includes_top_recommendations(self):
        from app.models.retrospective import RetrospectiveResult
        from app.services.retrospective_service import format_retrospective_for_writer

        result = RetrospectiveResult(
            chapter_range=[1, 3],
            scores=[],
            top_recommendations=["Fix pacing", "Deepen characters"],
        )

        text = format_retrospective_for_writer(result)
        assert "Fix pacing" in text
        assert "Deepen characters" in text
