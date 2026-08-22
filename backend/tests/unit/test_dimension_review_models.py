# backend/tests/unit/test_dimension_review_models.py
import pytest
from pydantic import ValidationError

from app.models.calibration import EvalDimension
from app.models.dimension_review import (
    DimensionIssue,
    DimensionReview,
    MergedReview,
)


class TestDimensionIssue:
    def test_valid_issue(self):
        issue = DimensionIssue(
            description="POV slip in paragraph 3",
            severity="major",
            line_hint="She knew what he was thinking",
        )
        assert issue.description == "POV slip in paragraph 3"
        assert issue.severity == "major"
        assert issue.line_hint == "She knew what he was thinking"

    def test_invalid_severity_rejected(self):
        with pytest.raises(ValidationError):
            DimensionIssue(
                description="Some issue",
                severity="critical",
            )

    def test_line_hint_defaults_empty(self):
        issue = DimensionIssue(
            description="Weak verb choice",
            severity="minor",
        )
        assert issue.line_hint == ""


class TestDimensionReview:
    def test_valid_review(self):
        review = DimensionReview(
            dimension=EvalDimension.CRAFT,
            score=7.5,
            issues=[
                DimensionIssue(description="Adverb overuse", severity="minor")
            ],
            strengths=["Strong sentence rhythm"],
            summary="Solid craft with minor polish needed.",
        )
        assert review.dimension == EvalDimension.CRAFT
        assert review.score == 7.5
        assert len(review.issues) == 1
        assert review.strengths == ["Strong sentence rhythm"]

    def test_score_below_1_rejected(self):
        with pytest.raises(ValidationError):
            DimensionReview(
                dimension=EvalDimension.VOICE_ORIGINALITY,
                score=0.5,
            )

    def test_score_above_10_rejected(self):
        """A score of 110 rescales to 11.0 (110/10), which still exceeds 10.0."""
        with pytest.raises(ValidationError):
            DimensionReview(
                dimension=EvalDimension.VOICE_ORIGINALITY,
                score=110.0,
            )

    def test_boundary_scores_valid(self):
        low = DimensionReview(
            dimension=EvalDimension.STRUCTURE_TENSION, score=1.0
        )
        high = DimensionReview(
            dimension=EvalDimension.STRUCTURE_TENSION, score=10.0
        )
        assert low.score == 1.0
        assert high.score == 10.0

    def test_score_85_rescaled_to_8_5(self):
        """Score of 85 (0-100 scale) should be rescaled to 8.5."""
        review = DimensionReview(
            dimension=EvalDimension.CHARACTER_AGENCY,
            score=85,
        )
        assert review.score == 8.5

    def test_score_10_3_clamped_to_10(self):
        """Score 10.3 (rounding artifact) should clamp to 10.0."""
        review = DimensionReview(
            dimension=EvalDimension.GENRE_PROMISE,
            score=10.3,
        )
        assert review.score == 10.0

    def test_score_15_rescaled_as_percentage(self):
        """Score of 15 should be divided by 10 -> 1.5."""
        review = DimensionReview(
            dimension=EvalDimension.CRAFT,
            score=15,
        )
        assert review.score == 1.5

    def test_empty_issues_and_strengths(self):
        review = DimensionReview(
            dimension=EvalDimension.VOICE_ORIGINALITY,
            score=6.0,
        )
        assert review.issues == []
        assert review.strengths == []
        assert review.summary == ""


class TestMergedReview:
    def test_valid_merged(self):
        merged = MergedReview(
            dimension_scores={
                "structure_tension": 7.0,
                "character_agency": 8.0,
                "voice_originality": 6.5,
                "craft": 7.5,
                "genre_promise": 8.0,
            },
            average_score=7.4,
            all_issues=[
                {"dimension": "craft", "description": "Adverb overuse", "severity": "minor"}
            ],
            all_strengths=[
                {"dimension": "character_agency", "strength": "Strong protagonist voice"}
            ],
            needs_revision=False,
            revision_dimensions=[],
            revision_feedback="",
        )
        assert merged.dimension_scores["craft"] == 7.5
        assert merged.average_score == 7.4
        assert len(merged.all_issues) == 1
        assert merged.needs_revision is False

    def test_no_revision_when_all_high(self):
        merged = MergedReview(
            dimension_scores={
                "structure_tension": 9.0,
                "character_agency": 8.5,
                "voice_originality": 9.0,
                "craft": 8.0,
                "genre_promise": 9.5,
            },
            average_score=8.8,
            all_issues=[],
            all_strengths=[
                {"dimension": "genre_promise", "strength": "Excellent pacing"}
            ],
            needs_revision=False,
            revision_dimensions=[],
            revision_feedback="",
        )
        assert merged.needs_revision is False
        assert merged.revision_dimensions == []

    def test_cost_tracking_defaults_zero(self):
        merged = MergedReview(
            dimension_scores={"craft": 5.0},
            average_score=5.0,
            all_issues=[],
            all_strengths=[],
            needs_revision=True,
            revision_dimensions=["craft"],
            revision_feedback="Needs significant craft improvements.",
        )
        assert merged.total_input_tokens == 0
        assert merged.total_output_tokens == 0
        assert merged.total_cost_usd == 0.0
