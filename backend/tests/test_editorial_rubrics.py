"""
Tests for editorial review models.

Validates:
- Pydantic model validation
- Evidence requirement enforcement
- Score distribution guidance
"""

import pytest
from app.models.editorial import (
    ConceptReview, OutlineReview, ChapterReview, CritiqueIssue, PerCriterionScore
)
from pydantic import ValidationError


class TestCritiqueIssue:
    """Test CritiqueIssue model validation."""

    def test_valid_critique_issue(self):
        """Test creating a valid critique issue."""
        issue = CritiqueIssue(
            issue="Character motivation unclear",
            evidence="The protagonist decides to leave without explanation in Chapter 2.",
            fix="Add a scene revealing why the character must leave."
        )
        assert issue.issue == "Character motivation unclear"
        assert len(issue.evidence) > 0

    def test_critique_requires_evidence(self):
        """Test that evidence field is required and non-empty."""
        with pytest.raises(ValidationError) as exc_info:
            CritiqueIssue(
                issue="Some issue",
                evidence="",  # Empty evidence
                fix="Some fix"
            )
        assert "evidence" in str(exc_info.value).lower()

    def test_critique_evidence_must_be_substantial(self):
        """Test that evidence must be at least 10 characters."""
        with pytest.raises(ValidationError):
            CritiqueIssue(
                issue="Issue",
                evidence="Short",  # Too short
                fix="Fix"
            )


class TestConceptReview:
    """Test ConceptReview model validation."""

    def test_valid_concept_review(self):
        """Test creating a valid concept review."""
        review = ConceptReview(
            overall_rating=6,
            persona_used="John W. Campbell Jr.",
            summary="Solid SF concept with good extrapolation but weak character motivation.",
            strengths=[
                "Novel scientific premise",
                "Clear high stakes",
                "Well-researched worldbuilding"
            ],
            issues=[
                CritiqueIssue(
                    issue="Protagonist motivation unclear",
                    evidence="She agrees to the mission after a single conversation.",
                    fix="Add backstory showing her personal investment in the problem."
                )
            ],
            per_criterion_scores={
                "Scientific Plausibility": PerCriterionScore(
                    criterion="Scientific Plausibility",
                    score=7,
                    comment="Extrapolations are rigorous and well-grounded."
                )
            },
            recommend_rewrite=False
        )
        assert review.overall_rating == 6
        assert review.persona_used == "John W. Campbell Jr."
        assert len(review.issues) == 1
        assert review.issues[0].evidence is not None

    def test_concept_review_score_range(self):
        """Test that scores must be 1-10."""
        with pytest.raises(ValidationError):
            ConceptReview(
                overall_rating=11,  # Invalid
                persona_used="Test",
                summary="Test",
                strengths=["a"],
                issues=[],
                per_criterion_scores={},
                recommend_rewrite=False
            )

    def test_concept_review_with_rewrite_needs_priorities(self):
        """Test that low-scoring reviews should have issues."""
        # This should work - just a warning, not a hard requirement
        review = ConceptReview(
            overall_rating=5,
            persona_used="Test Editor",
            summary="Concept needs significant work.",
            strengths=["Has potential"],
            issues=[
                CritiqueIssue(
                    issue="Weak premise",
                    evidence="The central conflict is not compelling.",
                    fix="Develop a more compelling core conflict."
                ),
                CritiqueIssue(
                    issue="Character depth lacking",
                    evidence="Characters make decisions without clear motivation.",
                    fix="Add backstory and clear goals for main characters."
                )
            ],
            per_criterion_scores={},
            recommend_rewrite=True,
            rewrite_priorities=["Strengthen core premise", "Develop character motivation"]
        )
        assert review.recommend_rewrite is True
        assert len(review.rewrite_priorities) > 0


class TestOutlineReview:
    """Test OutlineReview model validation."""

    def test_valid_outline_review(self):
        """Test creating a valid outline review."""
        review = OutlineReview(
            overall_assessment="Solid outline with good pacing but needs stronger transitions.",
            structure_quality=7,
            pacing_quality=6,
            strengths=["Clear scene progression", "Good escalation"],
            issues=[
                CritiqueIssue(
                    issue="Weak transition between scenes",
                    evidence="Scene 3 ends with climax, Scene 4 starts new subplot abruptly.",
                    fix="Add bridging scene or moment that connects the two."
                )
            ]
        )
        assert review.structure_quality >= 1
        assert review.structure_quality <= 10


class TestChapterReview:
    """Test ChapterReview model validation."""

    def test_valid_chapter_review(self):
        """Test creating a valid chapter review."""
        review = ChapterReview(
            overall_assessment="Strong prose with good character voice, but pacing drags in middle.",
            prose_quality=8,
            pacing_quality=6,
            character_authenticity=7,
            strengths=["Excellent dialogue", "Vivid descriptions"],
            issues=[
                CritiqueIssue(
                    issue="Pacing drags in second half",
                    evidence="Pages 8-12 contain extended internal monologue that slows momentum.",
                    fix="Break up the monologue with action or cut 30% of the introspection."
                )
            ]
        )
        assert review.prose_quality == 8
        assert review.character_authenticity == 7


class TestEvidenceRequirement:
    """Test that all reviews require evidence for critiques."""

    def test_issue_without_evidence_fails(self):
        """Test that creating an issue without evidence fails."""
        with pytest.raises(ValidationError):
            ConceptReview(
                overall_rating=5,
                persona_used="Test",
                summary="Test",
                strengths=["a"],
                issues=[
                    CritiqueIssue(
                        issue="Some problem",
                        evidence="",  # No evidence
                        fix="Fix it"
                    )
                ],
                per_criterion_scores={},
                recommend_rewrite=False
            )

    def test_all_issues_must_have_evidence(self):
        """Test that every issue in a review must have evidence."""
        # This should fail because one issue lacks evidence
        with pytest.raises(ValidationError):
            ConceptReview(
                overall_rating=6,
                persona_used="Editor",
                summary="Mixed review",
                strengths=["Good dialogue"],
                issues=[
                    CritiqueIssue(
                        issue="Issue 1",
                        evidence="Here is evidence for issue 1.",
                        fix="Fix it this way"
                    ),
                    CritiqueIssue(
                        issue="Issue 2",
                        evidence="",  # Missing!
                        fix="Fix it this way"
                    )
                ],
                per_criterion_scores={},
                recommend_rewrite=False
            )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
