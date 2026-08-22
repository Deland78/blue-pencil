"""Chapter Contract models for Phase 2.2.

A chapter contract defines the success criteria auto-generated from
an approved outline. Evaluators grade against the contract, not just
generic quality.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel


class EmotionalBeat(BaseModel):
    """An emotional beat that must land in the chapter."""

    description: str
    character: Optional[str] = None
    intensity: Literal["low", "medium", "high"]


class PlotThread(BaseModel):
    """A plot thread that should be advanced in the chapter."""

    thread_name: str
    advancement: str
    status: Literal["advance", "complicate", "resolve", "introduce"]


class ForeshadowingSeed(BaseModel):
    """A foreshadowing element to plant in the chapter."""

    element: str
    payoff_hint: str
    subtlety: Literal["overt", "embedded", "thematic"]


class NarrativeFunction(BaseModel):
    """The chapter's role within the larger story arc."""

    role: Literal[
        "setup",
        "rising_action",
        "midpoint",
        "escalation",
        "crisis",
        "climax",
        "falling_action",
        "resolution",
    ]
    arc_position: str
    chapter_promise: str


class ChapterContract(BaseModel):
    """Full contract for a chapter, combining all success criteria."""

    chapter_number: int
    emotional_beats: list[EmotionalBeat]
    plot_threads: list[PlotThread]
    foreshadowing_seeds: list[ForeshadowingSeed]
    narrative_function: NarrativeFunction
