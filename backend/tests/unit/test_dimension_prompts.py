"""Tests for dimension-specific evaluator prompts."""
from app.models.calibration import EvalDimension


class TestDimensionConfig:
    def test_every_dimension_has_config(self):
        # A new EvalDimension must ship its DIMENSION_CONFIG entry (else the
        # evaluator would KeyError). Loops the enum so it can't drift.
        from app.services.dimension_prompts import DIMENSION_CONFIG
        for dim in EvalDimension:
            assert dim.value in DIMENSION_CONFIG, f"Missing config for {dim.value}"

    def test_resonance_dimension_present(self):
        # UAT round-2 #12: the sixth dimension.
        from app.services.dimension_prompts import DIMENSION_CONFIG
        assert EvalDimension.RESONANCE.value == "resonance"
        assert DIMENSION_CONFIG["resonance"]["name"] == "Resonance"

    def test_each_config_has_required_keys(self):
        from app.services.dimension_prompts import DIMENSION_CONFIG
        for dim_key, config in DIMENSION_CONFIG.items():
            assert "name" in config, f"{dim_key} missing 'name'"
            assert "focus" in config, f"{dim_key} missing 'focus'"
            assert "score_anchors" in config, f"{dim_key} missing 'score_anchors'"


class TestBuildEvaluatorPrompts:
    def test_system_prompt_contains_dimension_name(self):
        from app.services.dimension_prompts import build_evaluator_system_prompt
        prompt = build_evaluator_system_prompt("craft", calibration_context="")
        assert "Craft" in prompt

    def test_system_prompt_requires_json_output(self):
        from app.services.dimension_prompts import build_evaluator_system_prompt
        prompt = build_evaluator_system_prompt("craft", calibration_context="")
        assert "JSON" in prompt

    def test_system_prompt_includes_calibration_when_provided(self):
        from app.services.dimension_prompts import build_evaluator_system_prompt
        ctx = "## CALIBRATION\nExample passage scored 8/10"
        prompt = build_evaluator_system_prompt("craft", calibration_context=ctx)
        assert "CALIBRATION" in prompt
        assert "scored 8/10" in prompt

    def test_system_prompt_omits_calibration_when_empty(self):
        from app.services.dimension_prompts import build_evaluator_system_prompt
        prompt = build_evaluator_system_prompt("craft", calibration_context="")
        assert "CALIBRATION" not in prompt

    def test_user_prompt_contains_passage(self):
        from app.services.dimension_prompts import build_evaluator_user_prompt
        prompt = build_evaluator_user_prompt("craft", "The cat sat on the mat.")
        assert "The cat sat on the mat." in prompt

    def test_user_prompt_specifies_score_range(self):
        from app.services.dimension_prompts import build_evaluator_user_prompt
        prompt = build_evaluator_user_prompt("craft", "test passage")
        assert "1-10" in prompt or "1 to 10" in prompt

    def test_score_anchors_define_what_earns_scores(self):
        from app.services.dimension_prompts import build_evaluator_system_prompt
        prompt = build_evaluator_system_prompt("structure_tension", calibration_context="")
        assert "5" in prompt or "typical" in prompt.lower()
