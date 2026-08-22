"""Unit tests for editorial_validator coercion logic."""


from app.services.editorial_validator import _coerce_review_data


class TestCoerceIssuesFromOpusFormat:
    """Test that _coerce_review_data maps Opus's varied issue formats to CritiqueIssue shape."""

    def test_coerce_issues_from_opus_area_concern_recommendation(self):
        """Opus returns {area, concern, recommendation} -- should map to {issue, evidence, fix}."""
        data = {
            "overall_rating": 7,
            "summary": "Good",
            "strengths": ["Strong opening"],
            "issues": [
                {"area": "Pacing", "concern": "Midpoint sags", "recommendation": "Add reversal scene"},
                {"problem": "Character", "detail": "Elena unmotivated in act 2", "suggestion": "Plant seeds earlier"},
            ],
            "per_criterion_scores": {},
            "recommend_rewrite": True,
            "rewrite_priorities": ["Fix pacing"],
        }
        coerced = _coerce_review_data(data)

        assert len(coerced["issues"]) == 2
        # First issue: area -> issue, concern -> evidence, recommendation -> fix
        assert coerced["issues"][0]["issue"] == "Pacing"
        assert "Midpoint sags" in coerced["issues"][0]["evidence"]
        assert "reversal" in coerced["issues"][0]["fix"]
        # Second issue: problem -> issue, detail -> evidence, suggestion -> fix
        assert coerced["issues"][1]["issue"] == "Character"
        assert "Elena unmotivated" in coerced["issues"][1]["evidence"]
        assert "Plant seeds" in coerced["issues"][1]["fix"]

    def test_coerce_issues_already_correct_format(self):
        """Issues already in {issue, evidence, fix} form should pass through unchanged."""
        data = {
            "overall_rating": 6,
            "summary": "Decent",
            "strengths": ["Good pacing"],
            "issues": [
                {"issue": "Pacing problem", "evidence": "Chapter 3 drags for 2000 words", "fix": "Cut the flashback"}
            ],
            "per_criterion_scores": {},
            "recommend_rewrite": False,
            "rewrite_priorities": [],
        }
        coerced = _coerce_review_data(data)

        assert coerced["issues"][0] == {
            "issue": "Pacing problem",
            "evidence": "Chapter 3 drags for 2000 words",
            "fix": "Cut the flashback",
        }

    def test_coerce_issues_weakness_example_resolution(self):
        """Opus may use {weakness, example, resolution} -- should map correctly."""
        data = {
            "issues": [
                {"weakness": "Dialogue", "example": "The bar scene feels stilted", "resolution": "Use subtext"},
            ],
        }
        coerced = _coerce_review_data(data)

        assert coerced["issues"][0]["issue"] == "Dialogue"
        assert "bar scene" in coerced["issues"][0]["evidence"]
        assert coerced["issues"][0]["fix"] == "Use subtext"

    def test_coerce_issues_missing_evidence_falls_back_to_issue(self):
        """When no evidence-like field exists, evidence defaults to the issue text."""
        data = {
            "issues": [
                {"area": "Pacing", "recommendation": "Speed things up"},
            ],
        }
        coerced = _coerce_review_data(data)

        assert coerced["issues"][0]["issue"] == "Pacing"
        # evidence should fall back to the issue text itself
        assert coerced["issues"][0]["evidence"] == "Pacing"
        assert coerced["issues"][0]["fix"] == "Speed things up"

    def test_coerce_issues_missing_fix_falls_back_to_empty(self):
        """When no fix-like field exists, fix defaults to 'No fix suggested'."""
        data = {
            "issues": [
                {"area": "Worldbuilding", "concern": "Not enough detail about the magic system"},
            ],
        }
        coerced = _coerce_review_data(data)

        assert coerced["issues"][0]["issue"] == "Worldbuilding"
        assert coerced["issues"][0]["evidence"] == "Not enough detail about the magic system"
        assert coerced["issues"][0]["fix"] == "No fix suggested"

    def test_coerce_issues_string_items_pass_through(self):
        """If an issue is a plain string, wrap it in the expected dict shape."""
        data = {
            "issues": [
                "Pacing is too slow",
            ],
        }
        coerced = _coerce_review_data(data)

        assert coerced["issues"][0]["issue"] == "Pacing is too slow"
        assert coerced["issues"][0]["evidence"] == "Pacing is too slow"
        assert coerced["issues"][0]["fix"] == "No fix suggested"

    def test_coerce_issues_empty_list(self):
        """Empty issues list should pass through unchanged."""
        data = {"issues": []}
        coerced = _coerce_review_data(data)
        assert coerced["issues"] == []

    def test_coerce_issues_not_present(self):
        """Missing issues key defaults to empty list for Pydantic compatibility."""
        data = {"overall_rating": 8}
        coerced = _coerce_review_data(data)
        assert coerced["issues"] == []

    def test_coerce_issues_with_context_field(self):
        """Opus may use 'context' as the evidence field."""
        data = {
            "issues": [
                {"issue": "Tension", "context": "The climax lacks stakes because the threat is abstract", "action": "Ground the threat in a specific personal loss"},
            ],
        }
        coerced = _coerce_review_data(data)

        assert coerced["issues"][0]["evidence"] == "The climax lacks stakes because the threat is abstract"
        assert coerced["issues"][0]["fix"] == "Ground the threat in a specific personal loss"


class TestCoerceOutlineReviewFields:
    """Test coercion of OutlineReview-specific fields that Opus returns as dicts."""

    def test_overall_assessment_dict_to_str(self):
        """Opus returns overall_assessment as {rating, description} -- extract description."""
        data = {
            "overall_assessment": {
                "rating": "ready_for_draft",
                "description": "Solid outline with minor cautions noted below.",
            },
        }
        coerced = _coerce_review_data(data)
        assert coerced["overall_assessment"] == "Solid outline with minor cautions noted below."

    def test_overall_assessment_dict_summary_key(self):
        """overall_assessment may use 'summary' key."""
        data = {
            "overall_assessment": {
                "rating": "strong_with_reservations",
                "summary": "Good structure but needs work.",
            },
        }
        coerced = _coerce_review_data(data)
        assert coerced["overall_assessment"] == "Good structure but needs work."

    def test_overall_assessment_dict_no_known_key(self):
        """Fallback: combine string values when no known key matches."""
        data = {
            "overall_assessment": {
                "rating": "good",
                "verdict": "Proceed with drafting.",
            },
        }
        coerced = _coerce_review_data(data)
        assert isinstance(coerced["overall_assessment"], str)
        assert "Proceed with drafting" in coerced["overall_assessment"]

    def test_overall_assessment_str_passthrough(self):
        """String overall_assessment should pass through unchanged."""
        data = {"overall_assessment": "Looks good."}
        coerced = _coerce_review_data(data)
        assert coerced["overall_assessment"] == "Looks good."

    def test_structure_quality_dict_to_int(self):
        """Opus returns structure_quality as {rating, analysis} -- extract rating as int."""
        data = {
            "structure_quality": {
                "rating": 8,
                "analysis": "Clear three-act structure with good scene weaving.",
            },
        }
        coerced = _coerce_review_data(data)
        assert coerced["structure_quality"] == 8

    def test_pacing_quality_dict_to_int(self):
        """Opus returns pacing_quality as {rating, analysis} -- extract rating as int."""
        data = {
            "pacing_quality": {
                "rating": 7,
                "analysis": "Mostly good but Act 2 sags.",
            },
        }
        coerced = _coerce_review_data(data)
        assert coerced["pacing_quality"] == 7

    def test_score_field_uses_score_key(self):
        """Score fields may use 'score' instead of 'rating'."""
        data = {"prose_quality": {"score": 9, "comment": "Excellent."}}
        coerced = _coerce_review_data(data)
        assert coerced["prose_quality"] == 9

    def test_score_field_int_passthrough(self):
        """Int score fields should pass through unchanged."""
        data = {"structure_quality": 8}
        coerced = _coerce_review_data(data)
        assert coerced["structure_quality"] == 8

    def test_continuity_concerns_dict_to_str(self):
        """Opus returns continuity_concerns as list of dicts -- extract concern text."""
        data = {
            "continuity_concerns": [
                {"concern": "No remaining backstory to reveal.", "detail": "This is fine."},
                {"concern": "Timeline inconsistency in chapter 3."},
            ],
        }
        coerced = _coerce_review_data(data)
        assert coerced["continuity_concerns"] == [
            "No remaining backstory to reveal.",
            "Timeline inconsistency in chapter 3.",
        ]

    def test_continuity_concerns_str_passthrough(self):
        """String continuity concerns pass through unchanged."""
        data = {"continuity_concerns": ["Already consistent.", "No issues."]}
        coerced = _coerce_review_data(data)
        assert coerced["continuity_concerns"] == ["Already consistent.", "No issues."]

    def test_continuity_flags_dict_to_str(self):
        """ChapterReview's continuity_flags should also be coerced."""
        data = {
            "continuity_flags": [
                {"flag": "Character name changed mid-chapter."},
            ],
        }
        coerced = _coerce_review_data(data)
        assert coerced["continuity_flags"] == ["Character name changed mid-chapter."]

    def test_revision_priorities_dict_to_str(self):
        """ChapterReview's revision_priorities list of dicts should be coerced."""
        data = {
            "revision_priorities": [
                {"priority": "Fix dialogue in scene 3"},
                {"item": "Tighten Act 2 pacing"},
            ],
        }
        coerced = _coerce_review_data(data)
        assert coerced["revision_priorities"] == [
            "Fix dialogue in scene 3",
            "Tighten Act 2 pacing",
        ]

    def test_full_outline_review_coercion(self):
        """End-to-end: a full Opus-style outline review should coerce to valid OutlineReview."""
        from app.services.editorial_validator import parse_outline_review
        from app.models.editorial import OutlineReview
        import json

        opus_response = json.dumps({
            "overall_assessment": {
                "rating": "ready_for_draft",
                "description": "Strong outline ready for drafting.",
            },
            "structure_quality": {"rating": 8, "analysis": "Clear three-act structure."},
            "pacing_quality": {"rating": 7, "analysis": "Good but Act 2 needs work."},
            "strengths": ["Strong opening", "Good character arcs"],
            "continuity_concerns": [
                {"concern": "No major continuity issues found."},
            ],
        })
        result = parse_outline_review(opus_response)
        assert isinstance(result, OutlineReview)
        assert result.structure_quality == 8
        assert result.pacing_quality == 7
        assert result.issues == []
        assert result.continuity_concerns == ["No major continuity issues found."]
