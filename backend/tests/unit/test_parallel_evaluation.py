"""Tests for the parallel dimension evaluation service."""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from app.models.calibration import EvalDimension
from app.models.dimension_review import DimensionIssue, DimensionReview

_SVC = "app.services.parallel_evaluation"


# ---------------------------------------------------------------------------
# TestParseDimensionReview
# ---------------------------------------------------------------------------
class TestParseDimensionReview:
    """Tests for parse_dimension_review()."""

    def test_valid_json_response(self):
        from app.services.parallel_evaluation import parse_dimension_review

        raw = json.dumps({
            "dimension": "craft",
            "score": 7.5,
            "issues": [
                {"description": "Some telling", "severity": "minor", "line_hint": "L12"},
            ],
            "strengths": ["Good dialogue"],
            "summary": "Solid craft overall.",
        })
        review = parse_dimension_review("craft", raw)
        assert review.dimension == EvalDimension.CRAFT
        assert review.score == 7.5
        assert len(review.issues) == 1
        assert review.issues[0].description == "Some telling"
        assert review.strengths == ["Good dialogue"]
        assert review.summary == "Solid craft overall."

    def test_rescales_percentage_score(self):
        from app.services.parallel_evaluation import parse_dimension_review

        raw = json.dumps({
            "dimension": "craft",
            "score": 85,
            "issues": [],
            "strengths": [],
            "summary": "High score.",
        })
        review = parse_dimension_review("craft", raw)
        assert review.score == 8.5

    def test_returns_error_review_on_invalid_json(self):
        from app.services.parallel_evaluation import parse_dimension_review

        review = parse_dimension_review("craft", "not JSON at all")
        assert review.score == 5.0
        assert len(review.issues) == 1
        assert "parse" in review.issues[0].description.lower() or "parse" in review.summary.lower()

    def test_extracts_json_from_markdown_fences(self):
        from app.services.parallel_evaluation import parse_dimension_review

        raw = (
            "Here is my evaluation:\n"
            "```json\n"
            + json.dumps({
                "dimension": "craft",
                "score": 7.0,
                "issues": [],
                "strengths": ["Precise language"],
                "summary": "Good.",
            })
            + "\n```\nThat's my review."
        )
        review = parse_dimension_review("craft", raw)
        assert review.score == 7.0
        assert review.strengths == ["Precise language"]

    def test_handles_missing_optional_fields(self):
        from app.services.parallel_evaluation import parse_dimension_review

        raw = json.dumps({
            "dimension": "voice_originality",
            "score": 6.0,
            "summary": "Adequate voice.",
        })
        review = parse_dimension_review("voice_originality", raw)
        assert review.dimension == EvalDimension.VOICE_ORIGINALITY
        assert review.score == 6.0
        assert review.issues == []
        assert review.strengths == []


# ---------------------------------------------------------------------------
# TestMergeDimensionReviews
# ---------------------------------------------------------------------------
class TestMergeDimensionReviews:
    """Tests for merge_dimension_reviews()."""

    def test_merges_all_dimension_scores(self):
        from app.services.parallel_evaluation import merge_dimension_reviews

        reviews = [
            DimensionReview(dimension=EvalDimension.CRAFT, score=8.0, summary="Good craft"),
            DimensionReview(dimension=EvalDimension.VOICE_ORIGINALITY, score=6.5, summary="OK voice"),
        ]
        merged = merge_dimension_reviews(reviews)
        assert merged.dimension_scores["craft"] == 8.0
        assert merged.dimension_scores["voice_originality"] == 6.5
        assert merged.average_score == pytest.approx(7.25)

    def test_identifies_below_threshold_dimensions(self):
        from app.services.parallel_evaluation import merge_dimension_reviews

        reviews = [
            DimensionReview(dimension=EvalDimension.VOICE_ORIGINALITY, score=5.5, summary="Weak"),
            DimensionReview(dimension=EvalDimension.CRAFT, score=8.0, summary="Strong"),
            DimensionReview(dimension=EvalDimension.STRUCTURE_TENSION, score=7.0, summary="At threshold"),
        ]
        merged = merge_dimension_reviews(reviews, threshold=7.0)
        # score < 7.0 means below threshold; score == 7.0 passes
        assert "voice_originality" in merged.revision_dimensions
        assert "craft" not in merged.revision_dimensions
        assert "structure_tension" not in merged.revision_dimensions
        assert merged.needs_revision is True

    def test_no_revision_when_all_above_threshold(self):
        from app.services.parallel_evaluation import merge_dimension_reviews

        reviews = [
            DimensionReview(dimension=EvalDimension.CRAFT, score=8.0, summary="Good"),
            DimensionReview(dimension=EvalDimension.VOICE_ORIGINALITY, score=7.0, summary="Fine"),
        ]
        merged = merge_dimension_reviews(reviews, threshold=7.0)
        assert merged.needs_revision is False
        assert merged.revision_dimensions == []

    def test_collects_issues_with_dimension_tag(self):
        from app.services.parallel_evaluation import merge_dimension_reviews

        reviews = [
            DimensionReview(
                dimension=EvalDimension.CRAFT,
                score=6.0,
                issues=[DimensionIssue(description="Too much telling", severity="moderate", line_hint="L5")],
                summary="Needs work",
            ),
        ]
        merged = merge_dimension_reviews(reviews)
        assert len(merged.all_issues) == 1
        issue = merged.all_issues[0]
        assert issue["dimension"] == "craft"
        assert issue["severity"] == "moderate"
        assert issue["description"] == "Too much telling"
        assert issue["line_hint"] == "L5"

    def test_builds_revision_feedback_text(self):
        from app.services.parallel_evaluation import merge_dimension_reviews
        reviews = [
            DimensionReview(
                dimension=EvalDimension.CRAFT, score=5.0,
                issues=[DimensionIssue(description="Flat prose", severity="major")],
                summary="Weak craft.",
            ),
            DimensionReview(
                dimension=EvalDimension.VOICE_ORIGINALITY, score=8.0,
                issues=[], strengths=["Strong voice"], summary="Strong voice.",
            ),
        ]
        merged = merge_dimension_reviews(reviews, threshold=7.0)
        assert "REVISE" in merged.revision_feedback
        assert "Craft" in merged.revision_feedback
        assert "Flat prose" in merged.revision_feedback
        assert "PRESERVE" in merged.revision_feedback
        assert "Strong voice" in merged.revision_feedback

    def test_revision_feedback_includes_passing_dimensions_as_preserve_context(self):
        from app.services.parallel_evaluation import merge_dimension_reviews
        reviews = [
            DimensionReview(
                dimension=EvalDimension.CRAFT, score=5.0,
                issues=[DimensionIssue(description="Flat prose", severity="major")],
                strengths=["Effective dialogue"], summary="Weak craft.",
            ),
            DimensionReview(
                dimension=EvalDimension.VOICE_ORIGINALITY, score=8.5,
                issues=[], strengths=["Distinctive narrator voice", "Fresh metaphors"],
                summary="Strong voice.",
            ),
            DimensionReview(
                dimension=EvalDimension.CHARACTER_AGENCY, score=7.5,
                issues=[DimensionIssue(description="Minor motivation gap", severity="minor")],
                strengths=["Protagonist drives the action"], summary="Solid character work.",
            ),
        ]
        merged = merge_dimension_reviews(reviews, threshold=7.0)
        assert "Craft" in merged.revision_feedback
        assert "Flat prose" in merged.revision_feedback
        assert "PRESERVE" in merged.revision_feedback or "preserve" in merged.revision_feedback.lower()
        assert "Voice" in merged.revision_feedback
        assert "Distinctive narrator voice" in merged.revision_feedback
        assert "Character" in merged.revision_feedback
        assert "Protagonist drives the action" in merged.revision_feedback

    def test_no_preserve_section_when_all_pass(self):
        from app.services.parallel_evaluation import merge_dimension_reviews
        reviews = [
            DimensionReview(dimension=EvalDimension.CRAFT, score=8.0, summary="Good"),
            DimensionReview(dimension=EvalDimension.VOICE_ORIGINALITY, score=7.5, summary="Fine"),
        ]
        merged = merge_dimension_reviews(reviews, threshold=7.0)
        assert merged.needs_revision is False
        assert merged.revision_feedback == ""

    def test_revision_feedback_shows_cross_dimension_tension(self):
        from app.services.parallel_evaluation import merge_dimension_reviews
        reviews = [
            DimensionReview(
                dimension=EvalDimension.STRUCTURE_TENSION, score=5.5,
                issues=[DimensionIssue(description="Pacing drags in paragraphs 3-7", severity="major")],
                summary="Slow middle section.",
            ),
            DimensionReview(
                dimension=EvalDimension.CHARACTER_AGENCY, score=8.0,
                strengths=["Interior monologue in paragraphs 3-7 reveals protagonist depth"],
                summary="Strong character interiority.",
            ),
        ]
        merged = merge_dimension_reviews(reviews, threshold=7.0)
        assert "Pacing drags in paragraphs 3-7" in merged.revision_feedback
        assert "Interior monologue in paragraphs 3-7" in merged.revision_feedback

    def test_full_five_dimension_merge_with_mixed_scores(self):
        """E2E: merge 5 dimensions with 2 failing, 3 passing.
        Verify revision feedback has REVISE and PRESERVE sections."""
        from app.services.parallel_evaluation import merge_dimension_reviews

        reviews = [
            DimensionReview(
                dimension=EvalDimension.STRUCTURE_TENSION, score=5.0,
                issues=[DimensionIssue(description="No tension in opening", severity="major")],
                strengths=[], summary="Weak opening.",
            ),
            DimensionReview(
                dimension=EvalDimension.CHARACTER_AGENCY, score=8.5,
                issues=[], strengths=["Protagonist makes bold choices"],
                summary="Excellent agency.",
            ),
            DimensionReview(
                dimension=EvalDimension.VOICE_ORIGINALITY, score=6.0,
                issues=[DimensionIssue(description="Generic metaphors", severity="moderate")],
                strengths=[], summary="Flat voice.",
            ),
            DimensionReview(
                dimension=EvalDimension.CRAFT, score=7.5,
                issues=[], strengths=["Clean prose", "Good dialogue"],
                summary="Solid craft.",
            ),
            DimensionReview(
                dimension=EvalDimension.GENRE_PROMISE, score=8.0,
                issues=[], strengths=["Genre conventions respected"],
                summary="Strong genre fit.",
            ),
        ]
        merged = merge_dimension_reviews(reviews, threshold=7.0)

        assert merged.needs_revision is True
        assert set(merged.revision_dimensions) == {"structure_tension", "voice_originality"}

        assert "REVISE" in merged.revision_feedback
        assert "No tension in opening" in merged.revision_feedback
        assert "Generic metaphors" in merged.revision_feedback

        assert "PRESERVE" in merged.revision_feedback
        assert "Protagonist makes bold choices" in merged.revision_feedback
        assert "Clean prose" in merged.revision_feedback
        assert "Genre conventions respected" in merged.revision_feedback

        assert merged.average_score == pytest.approx(7.0)
        assert len(merged.all_issues) == 2
        assert len(merged.all_strengths) == 4


# ---------------------------------------------------------------------------
# TestEvaluateDimension
# ---------------------------------------------------------------------------
class TestEvaluateDimension:
    """Tests for evaluate_dimension()."""

    @patch(f"{_SVC}.build_evaluator_user_prompt", return_value="user prompt")
    @patch(f"{_SVC}.build_evaluator_system_prompt", return_value="system prompt")
    @patch(f"{_SVC}.assemble_dimension_context", return_value="calibration ctx")
    @patch(f"{_SVC}.get_provider")
    def test_calls_provider_with_correct_args(
        self, mock_cls, mock_ctx, mock_sys, mock_usr,
    ):
        from app.services.parallel_evaluation import evaluate_dimension

        mock_provider = MagicMock()
        mock_cls.return_value = mock_provider

        mock_response = MagicMock()
        mock_response.content = json.dumps({
            "dimension": "craft",
            "score": 7.0,
            "issues": [],
            "strengths": ["Clean"],
            "summary": "Decent.",
        })
        mock_response.is_error = False
        mock_response.input_tokens = 100
        mock_response.output_tokens = 50
        mock_response.total_cost_usd = 0.01
        mock_response.cost_for_totals.return_value = 0.01
        mock_provider.chat.return_value = mock_response

        review, meta = evaluate_dimension(
            "craft",
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
        )

        # Provider constructed with correct params
        mock_cls.assert_called_once_with(model="sonnet", effort="high", timeout=600)
        # chat called correctly
        mock_provider.chat.assert_called_once()
        call_kwargs = mock_provider.chat.call_args
        assert call_kwargs.kwargs.get("allowed_tools") == []
        assert call_kwargs.kwargs.get("max_turns") == 1

        assert review.score == 7.0
        assert meta["input_tokens"] == 100
        assert meta["output_tokens"] == 50
        assert meta["cost_usd"] == 0.01

    @patch(f"{_SVC}.build_evaluator_user_prompt", return_value="user prompt")
    @patch(f"{_SVC}.build_evaluator_system_prompt", return_value="system prompt")
    @patch(f"{_SVC}.assemble_dimension_context", return_value="")
    @patch(f"{_SVC}.get_provider")
    def test_returns_default_review_on_cli_error(
        self, mock_cls, mock_ctx, mock_sys, mock_usr,
    ):
        from app.services.parallel_evaluation import evaluate_dimension

        mock_provider = MagicMock()
        mock_cls.return_value = mock_provider

        mock_response = MagicMock()
        mock_response.is_error = True
        mock_response.content = "CLI timed out"
        mock_response.input_tokens = 0
        mock_response.output_tokens = 0
        mock_response.total_cost_usd = 0.0
        mock_response.cost_for_totals.return_value = 0.0
        mock_provider.chat.return_value = mock_response

        review, meta = evaluate_dimension(
            "craft",
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
        )

        assert review.score == 5.0
        assert len(review.issues) == 1


# ---------------------------------------------------------------------------
# TestEvaluateAllDimensions
# ---------------------------------------------------------------------------
@patch(
    f"{_SVC}.consolidate_editorial_feedback",
    side_effect=lambda merged, reviews, draft: merged,
)
class TestEvaluateAllDimensions:
    """Tests for evaluate_all_dimensions()."""

    @patch(f"{_SVC}.evaluate_dimension")
    def test_runs_all_dimensions(self, mock_eval, _mock_consol):
        from app.services.parallel_evaluation import evaluate_all_dimensions

        def side_effect(dimension_key, **kwargs):
            return (
                DimensionReview(dimension=EvalDimension(dimension_key), score=7.5, summary="OK"),
                {"input_tokens": 200, "output_tokens": 100, "cost_usd": 0.05},
            )

        mock_eval.side_effect = side_effect

        merged = evaluate_all_dimensions(
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
        )

        # Count-agnostic: one evaluator per EvalDimension (grew to 6 with resonance).
        n = len(EvalDimension)
        assert mock_eval.call_count == n
        assert len(merged.dimension_scores) == n
        assert merged.average_score == pytest.approx(7.5)

    @patch(f"{_SVC}.evaluate_dimension")
    def test_handles_single_dimension_failure(self, mock_eval, _mock_consol):
        from app.services.parallel_evaluation import evaluate_all_dimensions

        def side_effect(dimension_key, **kwargs):
            if dimension_key == "craft":
                raise RuntimeError("CLI exploded")
            return (
                DimensionReview(dimension=EvalDimension(dimension_key), score=8.0, summary="Great"),
                {"input_tokens": 200, "output_tokens": 100, "cost_usd": 0.05},
            )

        mock_eval.side_effect = side_effect

        merged = evaluate_all_dimensions(
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
        )

        assert len(merged.dimension_scores) == len(EvalDimension)
        assert merged.dimension_scores["craft"] == 5.0

    @patch(f"{_SVC}.evaluate_dimension")
    def test_aggregates_token_costs(self, mock_eval, _mock_consol):
        from app.services.parallel_evaluation import evaluate_all_dimensions

        def side_effect(dimension_key, **kwargs):
            return (
                DimensionReview(dimension=EvalDimension(dimension_key), score=7.0, summary="OK"),
                {"input_tokens": 200, "output_tokens": 100, "cost_usd": 0.05},
            )

        mock_eval.side_effect = side_effect

        merged = evaluate_all_dimensions(
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
        )

        n = len(EvalDimension)
        assert merged.total_input_tokens == 200 * n
        assert merged.total_output_tokens == 100 * n
        assert merged.total_cost_usd == pytest.approx(0.05 * n)

    @patch(f"{_SVC}.evaluate_dimension")
    def test_accepts_subset_of_dimensions(self, mock_eval, _mock_consol):
        from app.services.parallel_evaluation import evaluate_all_dimensions

        def side_effect(dimension_key, **kwargs):
            return (
                DimensionReview(dimension=EvalDimension(dimension_key), score=7.5, summary="OK"),
                {"input_tokens": 200, "output_tokens": 100, "cost_usd": 0.05},
            )

        mock_eval.side_effect = side_effect

        merged = evaluate_all_dimensions(
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
            dimensions=["craft", "voice_originality"],
        )

        assert mock_eval.call_count == 2
        assert len(merged.dimension_scores) == 2

    @patch(f"{_SVC}.evaluate_dimension")
    def test_passes_contract_to_evaluate_dimension(self, mock_eval, _mock_consol):
        """Verify contract kwarg is forwarded to each evaluate_dimension call."""
        from app.services.parallel_evaluation import evaluate_all_dimensions

        contract = {"chapter_number": 1, "emotional_beats": [], "plot_threads": [], "foreshadowing_seeds": [], "narrative_function": {"role": "setup", "arc_position": "Act 1", "chapter_promise": "test"}}

        def side_effect(dimension_key, **kwargs):
            return (
                DimensionReview(dimension=EvalDimension(dimension_key), score=7.5, summary="OK"),
                {"input_tokens": 200, "output_tokens": 100, "cost_usd": 0.05},
            )

        mock_eval.side_effect = side_effect

        evaluate_all_dimensions(
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
            contract=contract,
        )

        # Each call should have contract in kwargs
        for call in mock_eval.call_args_list:
            assert call.kwargs["contract"] == contract


class TestEvaluateDimensionContractInjection:
    """Tests for contract injection into evaluate_dimension."""

    @patch(f"{_SVC}.build_evaluator_user_prompt", return_value="user prompt")
    @patch(f"{_SVC}.build_evaluator_system_prompt", return_value="system prompt")
    @patch(f"{_SVC}.assemble_dimension_context", return_value="calibration ctx")
    @patch(f"{_SVC}.get_provider")
    def test_contract_injected_into_system_prompt(
        self, mock_cls, mock_ctx, mock_sys_prompt, mock_usr,
    ):
        """When contract is provided, contract sections should be in calibration context."""
        from app.services.parallel_evaluation import evaluate_dimension

        mock_provider = MagicMock()
        mock_cls.return_value = mock_provider

        mock_response = MagicMock()
        mock_response.content = json.dumps({"score": 7.0, "issues": [], "strengths": [], "summary": "OK"})
        mock_response.is_error = False
        mock_response.input_tokens = 100
        mock_response.output_tokens = 50
        mock_response.total_cost_usd = 0.01
        mock_response.cost_for_totals.return_value = 0.01
        mock_provider.chat.return_value = mock_response

        contract = {
            "chapter_number": 1,
            "emotional_beats": [{"description": "Hero grieves", "character": "Hero", "intensity": "high"}],
            "plot_threads": [{"thread_name": "Quest", "advancement": "Begins journey", "status": "introduce"}],
            "foreshadowing_seeds": [],
            "narrative_function": {"role": "setup", "arc_position": "Act 1", "chapter_promise": "Hero finds purpose"},
        }

        evaluate_dimension(
            "craft",
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
            contract=contract,
        )

        # craft maps to emotional_beats + narrative_function
        # build_evaluator_system_prompt should be called with calibration_context
        # that contains the contract sections
        call_args = mock_sys_prompt.call_args
        cal_ctx = call_args.kwargs.get("calibration_context", call_args[0][1] if len(call_args[0]) > 1 else "")
        assert "Hero grieves" in cal_ctx
        assert "Hero finds purpose" in cal_ctx

    @patch(f"{_SVC}.build_evaluator_user_prompt", return_value="user prompt")
    @patch(f"{_SVC}.build_evaluator_system_prompt", return_value="system prompt")
    @patch(f"{_SVC}.assemble_dimension_context", return_value="calibration ctx")
    @patch(f"{_SVC}.get_provider")
    def test_no_contract_no_injection(
        self, mock_cls, mock_ctx, mock_sys_prompt, mock_usr,
    ):
        """Without contract, calibration_context should be unchanged."""
        from app.services.parallel_evaluation import evaluate_dimension

        mock_provider = MagicMock()
        mock_cls.return_value = mock_provider

        mock_response = MagicMock()
        mock_response.content = json.dumps({"score": 7.0, "issues": [], "strengths": [], "summary": "OK"})
        mock_response.is_error = False
        mock_response.input_tokens = 100
        mock_response.output_tokens = 50
        mock_response.total_cost_usd = 0.01
        mock_response.cost_for_totals.return_value = 0.01
        mock_provider.chat.return_value = mock_response

        evaluate_dimension(
            "craft",
            draft_text="Some text",
            genres=["fantasy"],
            project_id="proj1",
            chapter_number=1,
        )

        call_args = mock_sys_prompt.call_args
        cal_ctx = call_args.kwargs.get("calibration_context", call_args[0][1] if len(call_args[0]) > 1 else "")
        assert cal_ctx == "calibration ctx"
        assert "CONTRACT" not in cal_ctx
