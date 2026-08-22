"""Tests for retrospective data models."""
import pytest
from datetime import datetime
from pydantic import ValidationError


class TestTrajectoryScore:
    def test_valid_score(self):
        from app.models.retrospective import TrajectoryScore

        score = TrajectoryScore(
            dimension="emotional_trajectory",
            score=7.5,
            trend="rising",
            finding="Emotional stakes escalate well across chapters.",
            recommendation="Continue building toward the climax.",
        )
        assert score.dimension == "emotional_trajectory"
        assert score.score == 7.5
        assert score.trend == "rising"

    def test_score_min_boundary(self):
        from app.models.retrospective import TrajectoryScore

        score = TrajectoryScore(
            dimension="pacing_rhythm",
            score=1.0,
            trend="flat",
            finding="No variation.",
            recommendation="Vary pacing.",
        )
        assert score.score == 1.0

    def test_score_max_boundary(self):
        from app.models.retrospective import TrajectoryScore

        score = TrajectoryScore(
            dimension="pacing_rhythm",
            score=10.0,
            trend="rising",
            finding="Perfect.",
            recommendation="Keep it up.",
        )
        assert score.score == 10.0

    def test_score_below_min_rejected(self):
        from app.models.retrospective import TrajectoryScore

        with pytest.raises(ValidationError):
            TrajectoryScore(
                dimension="pacing_rhythm",
                score=0.5,
                trend="flat",
                finding="Bad.",
                recommendation="Fix it.",
            )

    def test_score_above_max_rejected(self):
        from app.models.retrospective import TrajectoryScore

        with pytest.raises(ValidationError):
            TrajectoryScore(
                dimension="pacing_rhythm",
                score=10.5,
                trend="flat",
                finding="Too high.",
                recommendation="N/A.",
            )

    def test_invalid_trend_rejected(self):
        from app.models.retrospective import TrajectoryScore

        with pytest.raises(ValidationError):
            TrajectoryScore(
                dimension="pacing_rhythm",
                score=5.0,
                trend="zigzag",
                finding="Chaotic.",
                recommendation="Stabilize.",
            )

    def test_all_valid_trends(self):
        from app.models.retrospective import TrajectoryScore

        for trend in ("rising", "falling", "flat", "oscillating"):
            score = TrajectoryScore(
                dimension="test",
                score=5.0,
                trend=trend,
                finding="ok",
                recommendation="ok",
            )
            assert score.trend == trend


class TestRetrospectiveResult:
    def test_valid_result(self):
        from app.models.retrospective import RetrospectiveResult, TrajectoryScore

        scores = [
            TrajectoryScore(
                dimension="emotional_trajectory",
                score=8.0,
                trend="rising",
                finding="Good emotional arc.",
                recommendation="Keep building.",
            ),
            TrajectoryScore(
                dimension="seed_viability",
                score=6.0,
                trend="flat",
                finding="Seeds stagnating.",
                recommendation="Nurture planted seeds.",
            ),
        ]
        result = RetrospectiveResult(
            chapter_range=[1, 3],
            scores=scores,
            overall_assessment="Solid start with room for growth.",
            top_recommendations=["Nurture seeds", "Vary pacing"],
        )
        assert result.chapter_range == [1, 3]
        assert len(result.scores) == 2
        assert result.overall_assessment == "Solid start with room for growth."

    def test_average_score_computed(self):
        from app.models.retrospective import RetrospectiveResult, TrajectoryScore

        scores = [
            TrajectoryScore(
                dimension="a", score=8.0, trend="rising",
                finding="f", recommendation="r",
            ),
            TrajectoryScore(
                dimension="b", score=6.0, trend="flat",
                finding="f", recommendation="r",
            ),
            TrajectoryScore(
                dimension="c", score=10.0, trend="rising",
                finding="f", recommendation="r",
            ),
        ]
        result = RetrospectiveResult(chapter_range=[1, 3], scores=scores)
        assert result.average_score == 8.0

    def test_average_score_empty_scores(self):
        from app.models.retrospective import RetrospectiveResult

        result = RetrospectiveResult(chapter_range=[1, 3], scores=[])
        assert result.average_score == 0.0

    def test_chapter_range_must_have_two_elements(self):
        from app.models.retrospective import RetrospectiveResult

        with pytest.raises(ValidationError):
            RetrospectiveResult(chapter_range=[1])

    def test_chapter_range_rejects_three_elements(self):
        from app.models.retrospective import RetrospectiveResult

        with pytest.raises(ValidationError):
            RetrospectiveResult(chapter_range=[1, 2, 3])

    def test_cost_defaults(self):
        from app.models.retrospective import RetrospectiveResult

        result = RetrospectiveResult(chapter_range=[4, 6])
        assert result.input_tokens == 0
        assert result.output_tokens == 0
        assert result.cost_usd == 0.0

    def test_created_at_has_default(self):
        from app.models.retrospective import RetrospectiveResult

        result = RetrospectiveResult(chapter_range=[1, 3])
        assert isinstance(result.created_at, datetime)

    def test_serialization_includes_average_score(self):
        from app.models.retrospective import RetrospectiveResult, TrajectoryScore

        scores = [
            TrajectoryScore(
                dimension="a", score=7.0, trend="rising",
                finding="f", recommendation="r",
            ),
        ]
        result = RetrospectiveResult(chapter_range=[1, 3], scores=scores)
        data = result.model_dump()
        assert "average_score" in data
        assert data["average_score"] == 7.0
