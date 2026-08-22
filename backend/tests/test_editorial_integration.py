"""
Integration test for editorial models and validators.
Tests that the editorial system works end-to-end with FastAPI.
"""

import pytest
import json
from app.models.editorial import ConceptReview, CritiqueIssue
from app.services.editorial_validator import parse_concept_review, analyze_score_distribution


class TestEditorialIntegration:
    """Integration tests for editorial system."""

    def test_concept_review_model_from_llm_response(self):
        """Test that LLM response can be parsed into ConceptReview model."""
        # Simulated LLM response
        llm_response = json.dumps({
            "overall_rating": 6,
            "persona_used": "Editor",
            "summary": "Solid SF concept with good extrapolation but weak character motivation.",
            "strengths": [
                "Novel scientific premise",
                "Clear high stakes",
                "Well-researched worldbuilding"
            ],
            "issues": [
                {
                    "issue": "Protagonist motivation unclear",
                    "evidence": "She agrees to the mission after a single conversation with no explanation.",
                    "fix": "Add backstory revealing her personal investment in the problem."
                }
            ],
            "per_criterion_scores": {
                "Scientific Plausibility": {
                    "criterion": "Scientific Plausibility",
                    "score": 7,
                    "comment": "Extrapolations are rigorous and well-grounded."
                }
            },
            "recommend_rewrite": False
        })

        # Parse and validate
        review = parse_concept_review(llm_response, fallback_to_dict=False)

        # Should be valid ConceptReview instance
        assert isinstance(review, ConceptReview)
        assert review.overall_rating == 6
        assert len(review.issues) == 1
        assert review.issues[0].evidence is not None

    def test_evidence_requirement_enforced(self):
        """Test that ConceptReview enforces evidence in issues."""
        # Try to create review without evidence - should fail
        with pytest.raises(Exception):  # ValidationError
            ConceptReview(
                overall_rating=6,
                persona_used="Test",
                summary="Test",
                strengths=["a"],
                issues=[
                    CritiqueIssue(
                        issue="Problem",
                        evidence="",  # Empty evidence - should fail
                        fix="Fix"
                    )
                ],
                per_criterion_scores={},
                recommend_rewrite=False
            )

    def test_score_distribution_analysis(self):
        """Test score distribution analysis utility."""
        reviews = [
            ConceptReview(
                overall_rating=5,
                persona_used="Editor 1",
                summary="Below average",
                strengths=[],
                issues=[
                    CritiqueIssue(
                        issue="Weak premise",
                        evidence="The central idea is not compelling.",
                        fix="Strengthen the core concept."
                    ),
                    CritiqueIssue(
                        issue="Poor character motivation",
                        evidence="Characters lack clear goals.",
                        fix="Develop stronger character arcs."
                    )
                ],
                per_criterion_scores={},
                recommend_rewrite=True
            ),
            ConceptReview(
                overall_rating=7,
                persona_used="Editor 2",
                summary="Good work",
                strengths=["Good dialogue"],
                issues=[],
                per_criterion_scores={},
                recommend_rewrite=False
            ),
            ConceptReview(
                overall_rating=8,
                persona_used="Editor 3",
                summary="Exceptional",
                strengths=["Excellent premise", "Strong characters"],
                issues=[],
                per_criterion_scores={},
                recommend_rewrite=False
            ),
        ]

        stats = analyze_score_distribution(reviews)

        assert stats["count"] == 3
        assert stats["mean"] == pytest.approx(6.67, rel=0.1)
        assert stats["min"] == 5
        assert stats["max"] == 8
        assert stats["typical_5_7_count"] == 2  # 5 and 7 are in typical range
        assert stats["exceptional_8_count"] == 1

class TestEditorialResponseVariation:
    """Test that editorial responses can vary based on content, not be fixed."""

    def test_multiple_reviews_can_have_different_scores(self):
        """Verify that reviews are not coerced to identical scores."""
        review1 = ConceptReview(
            overall_rating=4,  # Low score
            persona_used="Editor",
            summary="Weak concept",
            strengths=[],
            issues=[
                CritiqueIssue(
                    issue="Poor premise",
                    evidence="The idea lacks novelty.",
                    fix="Develop a more original concept."
                ),
                CritiqueIssue(
                    issue="Weak character development",
                    evidence="Characters have no depth or motivation.",
                    fix="Develop compelling character arcs."
                )
            ],
            per_criterion_scores={},
            recommend_rewrite=True
        )

        review2 = ConceptReview(
            overall_rating=9,  # High score
            persona_used="Editor",
            summary="Exceptional work",
            strengths=["Original", "Compelling", "Well-structured"],
            issues=[],  # No issues
            per_criterion_scores={},
            recommend_rewrite=False
        )

        # Scores should be different
        assert review1.overall_rating != review2.overall_rating
        assert len(review1.issues) != len(review2.issues)
        assert review1.recommend_rewrite != review2.recommend_rewrite

    def test_reviews_vary_by_criterion_scores(self):
        """Test that per-criterion scores can vary independently."""
        from app.models.editorial import PerCriterionScore

        review1 = ConceptReview(
            overall_rating=6,
            persona_used="Editor",
            summary="Mixed",
            strengths=["Some good elements"],
            issues=[
                CritiqueIssue(
                    issue="Weak in areas",
                    evidence="Some aspects need work.",
                    fix="Improve weaker elements."
                )
            ],
            per_criterion_scores={
                "Originality": PerCriterionScore(
                    criterion="Originality",
                    score=8,
                    comment="Very original"
                ),
                "Execution": PerCriterionScore(
                    criterion="Execution",
                    score=5,
                    comment="Could be better"
                ),
            },
            recommend_rewrite=True
        )

        # Scores vary by criterion
        scores = [s.score for s in review1.per_criterion_scores.values()]
        assert max(scores) != min(scores)  # Not all the same


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
