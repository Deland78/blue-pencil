"""Review + issue models (Phase 2, attribution/review v1, docs/fdd.md).

A ``Review`` is one editorial pass over a manuscript version: a letter plus a
scorecard. Each ``ReviewIssue`` is a single note — severity, an optional text
anchor into a block, a proposed fix, and a lifecycle state. Both persist with
Mongo's ``_id`` alias, mirroring the Phase-1 document models.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import List, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Severity(str, Enum):
    MUST = "must"
    SHOULD = "should"
    COULD = "could"
    STRENGTH = "strength"


class IssueState(str, Enum):
    OPEN = "open"
    APPLIED = "applied"
    DISMISSED = "dismissed"


class IssueAnchor(BaseModel):
    block_id: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    matched_text: str

    @model_validator(mode="after")
    def _end_after_start(self) -> "IssueAnchor":
        if self.end < self.start:
            raise ValueError(
                f"anchor end ({self.end}) must be >= start ({self.start})"
            )
        return self


class ReviewIssue(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: uuid4().hex, alias="_id")
    review_id: str
    project_id: str
    severity: Severity
    dimension: str
    summary: str
    quote: str
    anchor: Optional[IssueAnchor] = None
    proposed_fix: Optional[str] = None
    pending_fix: Optional[dict] = None
    rule_ids: List[str] = Field(default_factory=list)
    state: IssueState = IssueState.OPEN
    dismiss_reason: Optional[str] = None
    thread: List[dict] = Field(default_factory=list)
    # Voice-drift dimension only (dimension == "voice_drift"): the nearest
    # approved anchor's text, for the FDD §2.8 contrast pairing ("this reads
    # AI-generic" vs. "this sounds like you"). None for every other dimension.
    contrast: Optional[str] = None
    contrast_anchor_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ScoreEntry(BaseModel):
    dimension: str
    score: int = Field(ge=1, le=10)
    anchor_sentence: str
    move_up: str
    rule_ids: List[str] = Field(default_factory=list)


class Review(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: uuid4().hex, alias="_id")
    project_id: str
    # None for a concept-basis read (GW3.2 c1) — no manuscript version is pinned;
    # a manuscript read always carries the reviewed version's number.
    version_number: Optional[int] = None
    depth: str
    # "manuscript" (default, today's behavior) or "concept" (a letter-only read of
    # the concept doc — no comments pass, no manuscript-version machinery).
    basis: Literal["manuscript", "concept"] = "manuscript"
    persona: str = "house-editor"
    letter_md: str = ""
    scorecard: List[ScoreEntry] = Field(default_factory=list)
    status: str = "running"
    job_id: str
    ledger: dict = Field(default_factory=dict)
    # Context disclosure (FDD §3, DM1): what the review job knew — the
    # "what the AI knew" affordance.
    context: dict = Field(default_factory=dict)   # {"voice_anchor_ids": [...], "rule_ids": [...]}
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
