"""Pydantic models for dimension-focused parallel evaluation reviews."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.models.calibration import EvalDimension


class DimensionIssue(BaseModel):
    """A single issue found during dimension evaluation."""

    description: str
    severity: Literal["minor", "moderate", "major"]
    line_hint: str = ""


class DimensionReview(BaseModel):
    """Evaluation result from a single dimension evaluator."""

    dimension: EvalDimension
    score: float = Field(ge=1.0, le=10.0)
    issues: list[DimensionIssue] = []
    strengths: list[str] = []
    summary: str = ""

    @field_validator("score", mode="before")
    @classmethod
    def rescale_score(cls, v: float) -> float:
        """Rescale scores that arrive on the wrong scale.

        - 10.0 < v <= 10.5  -> clamp to 10.0 (rounding artifacts)
        - v > 10.5           -> divide by 10  (0-100 percentage scale)
        """
        if isinstance(v, (int, float)):
            if 10.0 < v <= 10.5:
                return 10.0
            if v > 10.5:
                return v / 10.0
        return v


class MergedReview(BaseModel):
    """Aggregated result from all dimension evaluators."""

    dimension_scores: dict[str, float]
    average_score: float
    all_issues: list[dict]
    all_strengths: list[dict]
    needs_revision: bool
    revision_dimensions: list[str]
    revision_feedback: str
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cost_usd: float = 0.0
