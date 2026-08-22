"""
Pydantic models for editorial reviews and critiques.

Defines structured schemas for BookEditor agent output, including
evidence-backed critiques and per-criterion scoring.
"""

from pydantic import BaseModel, Field, validator
from typing import Dict, List, Optional


class CritiqueIssue(BaseModel):
    """A single critique issue with required evidence and suggested fix."""

    issue: str = Field(
        description="Brief statement of the problem or area for improvement"
    )
    evidence: str = Field(
        description="Specific quote or paraphrased example from the text demonstrating the issue. "
        "REQUIRED - must cite or reference concrete text."
    )
    fix: str = Field(
        description="Specific, actionable suggestion for addressing the issue"
    )

    @validator("evidence")
    def evidence_not_empty(cls, v):
        """Ensure evidence is not empty or generic."""
        if not v or v.strip() == "":
            raise ValueError("Evidence field cannot be empty. Must cite specific text.")
        if len(v) < 10:
            raise ValueError(
                "Evidence must be substantial. Provide specific quote or detailed reference."
            )
        return v


class PerCriterionScore(BaseModel):
    """Score for a single evaluation criterion."""

    criterion: str = Field(description="Name of the criterion")
    score: int = Field(ge=1, le=10, description="Score from 1 to 10")
    comment: str = Field(description="Brief explanation of this score")


class ConceptReview(BaseModel):
    """Editorial review of a story concept with evidence-backed feedback."""

    overall_rating: int = Field(
        ge=1, le=10, description="Overall score from 1 to 10. Bias toward 5-7 (typical), 8 (exceptional), 9+ (rare)."
    )
    persona_used: str = Field(
        default="Unknown",
        description="Name of the editor persona used (e.g., 'John W. Campbell Jr.')"
    )
    summary: str = Field(
        description="1-2 sentence overview of the concept and overall assessment"
    )
    strengths: List[str] = Field(
        description="List of 3-5 key strengths of the concept"
    )
    issues: List[CritiqueIssue] = Field(
        description="List of areas for improvement, each with evidence and suggested fix"
    )
    per_criterion_scores: Dict[str, PerCriterionScore] = Field(
        description="Scores for each evaluation criterion (e.g., {'Originality': {...}, 'Plot Structure': {...}})"
    )
    recommend_rewrite: bool = Field(
        description="Whether a rewrite/revision is recommended before proceeding"
    )
    rewrite_priorities: Optional[List[str]] = Field(
        default=None,
        description="If rewrite recommended, ordered list of top priorities to address"
    )

    @validator("overall_rating")
    def validate_score_distribution(cls, v):
        """Warn if score is not in typical range, but allow all scores."""
        # Note: LLM will be instructed to prefer 5-7, but we allow full range
        return v

    @validator("issues")
    def issues_not_empty_if_problems(cls, v, values):
        """Ensure issues are provided if recommend_rewrite is True."""
        # This is validated after overall_rating is processed
        if "overall_rating" in values and values["overall_rating"] < 6:
            if not v or len(v) < 2:
                raise ValueError(
                    "If overall rating is below 6, provide at least 2 detailed issues with evidence"
                )
        return v

    class Config:
        json_schema_extra = {
            "example": {
                "overall_rating": 6,
                "persona_used": "John W. Campbell Jr.",
                "summary": "Intriguing SF premise with solid scientific grounding, but character motivation needs development.",
                "strengths": [
                    "Novel extrapolation of quantum mechanics",
                    "Scientifically plausible world-building",
                    "Clear high stakes for humanity"
                ],
                "issues": [
                    {
                        "issue": "Main character's motivation for taking the mission is unclear",
                        "evidence": "Protagonist 'agrees to the mission' after a brief conversation, but no prior setup suggests why she would risk everything.",
                        "fix": "Add a scene earlier establishing her personal connection to the concept (e.g., loss of loved one, previous research investment)"
                    },
                    {
                        "issue": "Supporting character serves plot function but lacks distinct personality",
                        "evidence": "The AI advisor only delivers exposition and technical explanations; no memorable traits or voice.",
                        "fix": "Give the AI a distinctive perspective or personality that creates tension with the protagonist."
                    }
                ],
                "per_criterion_scores": {
                    "Scientific Plausibility": {
                        "criterion": "Scientific Plausibility",
                        "score": 7,
                        "comment": "Extrapolations follow logically from stated premises. Minor quibbles in physics details don't undermine core idea."
                    },
                    "Concept Originality": {
                        "criterion": "Concept Originality",
                        "score": 6,
                        "comment": "Solid SF concept, but similar explores have been done (Arrival, A Brief History of Time)."
                    }
                },
                "recommend_rewrite": True,
                "rewrite_priorities": [
                    "Develop protagonist's personal motivation and background",
                    "Deepen supporting character personalities",
                    "Add more worldbuilding detail on the alien communication system"
                ]
            }
        }


class OutlineReview(BaseModel):
    """Editorial review of a chapter outline."""

    overall_assessment: str = Field(
        description="1-2 sentence overall assessment of the outline"
    )
    structure_quality: int = Field(
        ge=1, le=10, description="Score for outline structure (1-10)"
    )
    pacing_quality: int = Field(
        ge=1, le=10, description="Score for pacing and flow (1-10)"
    )
    strengths: List[str] = Field(description="Key strengths of the outline")
    issues: List[CritiqueIssue] = Field(
        description="Areas for improvement, each with evidence and fix"
    )
    continuity_concerns: Optional[List[str]] = Field(
        default=None,
        description="Any continuity issues flagged that reference the story bible or established facts"
    )
    revision_suggestions: Optional[List[str]] = Field(
        default=None,
        description="Specific suggestions for revising the outline"
    )


class ChapterReview(BaseModel):
    """Editorial review of written chapter prose."""

    overall_assessment: str = Field(
        description="1-2 sentence overall assessment of the chapter"
    )
    prose_quality: int = Field(
        ge=1, le=10, description="Score for prose clarity and style (1-10)"
    )
    pacing_quality: int = Field(
        ge=1, le=10, description="Score for pacing and momentum (1-10)"
    )
    character_authenticity: int = Field(
        ge=1, le=10, description="Score for character voice and authenticity (1-10)"
    )
    strengths: List[str] = Field(description="Key strengths of the chapter")
    issues: List[CritiqueIssue] = Field(
        description="Areas for improvement, each with specific text examples and fixes"
    )
    continuity_flags: Optional[List[str]] = Field(
        default=None,
        description="Any continuity or story bible conflicts noted"
    )
    revision_priorities: Optional[List[str]] = Field(
        default=None,
        description="Top priorities for revision"
    )
