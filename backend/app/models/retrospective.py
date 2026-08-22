"""Retrospective data models for Phase 2.3 — Multi-Chapter Retrospective.

A periodic arc-level evaluator that assesses story trajectory across
approved chapters, scoring emotional trajectory, seed viability,
character coherence, pacing rhythm, and thematic consistency.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, computed_field


class TrajectoryScore(BaseModel):
    """Score for a single retrospective dimension."""

    dimension: str
    score: float = Field(ge=1.0, le=10.0)
    trend: Literal["rising", "falling", "flat", "oscillating"]
    finding: str
    recommendation: str


class RetrospectiveResult(BaseModel):
    """Full result of a multi-chapter retrospective evaluation."""

    chapter_range: list[int] = Field(min_length=2, max_length=2)
    scores: list[TrajectoryScore] = []
    overall_assessment: str = ""
    top_recommendations: list[str] = []
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def average_score(self) -> float:
        """Mean score across all trajectory dimensions."""
        if not self.scores:
            return 0.0
        return sum(s.score for s in self.scores) / len(self.scores)
