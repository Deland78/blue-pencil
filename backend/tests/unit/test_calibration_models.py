# backend/tests/unit/test_calibration_models.py
import pytest
from app.models.calibration import (
    EvalDimension,
    RuleType,
    ScopeLevel,
    SourceType,
    Provenance,
    RuleScope,
    CalibrationExampleCreate,
    EditorialRuleCreate,
)


class TestEvalDimension:
    def test_all_five_dimensions_exist(self):
        dims = [d.value for d in EvalDimension]
        assert "structure_tension" in dims
        assert "character_agency" in dims
        assert "voice_originality" in dims
        assert "craft" in dims
        assert "genre_promise" in dims

    def test_enum_count(self):
        # 6 dimensions since UAT round-2 #12 added 'resonance'.
        assert len(EvalDimension) == 6
        assert "resonance" in {d.value for d in EvalDimension}


class TestCalibrationExampleCreate:
    def test_valid_example(self):
        ex = CalibrationExampleCreate(
            passage="The engine ticked in the heat like a clock winding down.",
            dimension=EvalDimension.VOICE_ORIGINALITY,
            score=8.0,
            annotation="Fresh simile doing double work — literal and thematic.",
            provenance=Provenance(
                source_type=SourceType.CRAFT_BOOK,
                source_name="Stein on Writing, Ch. 4",
            ),
        )
        assert ex.passage.startswith("The engine")
        assert ex.score == 8.0

    def test_score_below_1_rejected(self):
        with pytest.raises(ValueError):
            CalibrationExampleCreate(
                passage="x " * 50,
                dimension=EvalDimension.CRAFT,
                score=0.5,
                annotation="Too low",
                provenance=Provenance(
                    source_type=SourceType.USER_SCORED,
                    source_name="Draft Ch.1",
                ),
            )

    def test_score_above_10_rejected(self):
        with pytest.raises(ValueError):
            CalibrationExampleCreate(
                passage="x " * 50,
                dimension=EvalDimension.CRAFT,
                score=10.5,
                annotation="Too high",
                provenance=Provenance(
                    source_type=SourceType.USER_SCORED,
                    source_name="Draft Ch.1",
                ),
            )

    def test_passage_too_short_rejected(self):
        with pytest.raises(ValueError):
            CalibrationExampleCreate(
                passage="Too short.",
                dimension=EvalDimension.CRAFT,
                score=5.0,
                annotation="Needs more context",
                provenance=Provenance(
                    source_type=SourceType.USER_SCORED,
                    source_name="Draft",
                ),
            )


class TestEditorialRuleCreate:
    def test_valid_deduction_rule(self):
        rule = EditorialRuleCreate(
            rule="Drop 2 points on Structure when a character makes an unearned revelation.",
            dimension=EvalDimension.STRUCTURE_TENSION,
            rule_type=RuleType.DEDUCTION,
            penalty_points=2.0,
            scope=RuleScope(level=ScopeLevel.UNIVERSAL),
        )
        assert rule.penalty_points == 2.0
        assert rule.scope.level == ScopeLevel.UNIVERSAL

    def test_deduction_without_penalty_rejected(self):
        with pytest.raises(ValueError):
            EditorialRuleCreate(
                rule="Drop points for something.",
                dimension=EvalDimension.STRUCTURE_TENSION,
                rule_type=RuleType.DEDUCTION,
                penalty_points=None,
                scope=RuleScope(level=ScopeLevel.UNIVERSAL),
            )

    def test_genre_scope_requires_genre(self):
        with pytest.raises(ValueError):
            EditorialRuleCreate(
                rule="A genre rule without a genre.",
                dimension=EvalDimension.GENRE_PROMISE,
                rule_type=RuleType.POSITIVE_GUIDANCE,
                scope=RuleScope(level=ScopeLevel.GENRE, genre=None),
            )

    def test_project_scope_requires_project_id(self):
        with pytest.raises(ValueError):
            EditorialRuleCreate(
                rule="A project rule without a project.",
                dimension=EvalDimension.CRAFT,
                rule_type=RuleType.POSITIVE_GUIDANCE,
                scope=RuleScope(level=ScopeLevel.PROJECT, project_id=None),
            )
