"""Pydantic models for taste calibration data — examples and editorial rules."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, validator


class EvalDimension(str, Enum):
    STRUCTURE_TENSION = "structure_tension"
    CHARACTER_AGENCY = "character_agency"
    VOICE_ORIGINALITY = "voice_originality"
    CRAFT = "craft"
    GENRE_PROMISE = "genre_promise"
    # UAT round-2 #12: does the story mean more than its events? The dimension the
    # greatest writers (O'Connor, Joyce, Homer) work in — embodied meaning + the
    # earned revelation, distinct from craft/voice/structure/character/genre.
    RESONANCE = "resonance"


class RuleType(str, Enum):
    DEDUCTION = "deduction"
    LOOKBACK_TRIGGER = "lookback_trigger"
    POSITIVE_GUIDANCE = "positive_guidance"


class ScopeLevel(str, Enum):
    UNIVERSAL = "universal"
    GENRE = "genre"
    PROJECT = "project"
    CHAPTER = "chapter"


class SourceType(str, Enum):
    CRAFT_BOOK = "craft_book"
    WEB_MINED = "web_mined"
    USER_SCORED = "user_scored"
    AI_PROPOSED = "ai_proposed"


class Provenance(BaseModel):
    source_type: SourceType
    source_name: str
    source_url: Optional[str] = None
    project_id: Optional[str] = None
    chapter_number: Optional[int] = None


class RuleScope(BaseModel):
    level: ScopeLevel
    genre: Optional[str] = None
    project_id: Optional[str] = None
    chapter_number: Optional[int] = None

    @validator("genre", always=True)
    def genre_required_for_genre_scope(cls, v, values):
        if values.get("level") == ScopeLevel.GENRE and not v:
            raise ValueError("genre is required when scope level is 'genre'")
        return v

    @validator("project_id", always=True)
    def project_required_for_project_scope(cls, v, values):
        level = values.get("level")
        if level in (ScopeLevel.PROJECT, ScopeLevel.CHAPTER) and not v:
            raise ValueError(f"project_id is required when scope level is '{level}'")
        return v


# --- CalibrationExample ---

_MIN_PASSAGE_WORDS = 10  # Relaxed from spec's 50 for flexibility during early calibration
_MAX_PASSAGE_WORDS = 500


class CalibrationExampleCreate(BaseModel):
    passage: str
    dimension: EvalDimension
    score: float
    annotation: str = ""
    provenance: Provenance
    genre: Optional[str] = None

    @validator("score")
    def score_in_range(cls, v):
        if v < 1.0 or v > 10.0:
            raise ValueError("score must be between 1.0 and 10.0")
        return v

    @validator("passage")
    def passage_length(cls, v):
        word_count = len(v.split())
        if word_count < _MIN_PASSAGE_WORDS:
            raise ValueError(
                f"passage must be at least {_MIN_PASSAGE_WORDS} words"
            )
        if word_count > _MAX_PASSAGE_WORDS:
            raise ValueError(
                f"passage must be at most {_MAX_PASSAGE_WORDS} words"
            )
        return v


class CalibrationExampleUpdate(BaseModel):
    passage: Optional[str] = None
    dimension: Optional[EvalDimension] = None
    score: Optional[float] = None
    annotation: Optional[str] = None
    genre: Optional[str] = None

    @validator("score")
    def score_in_range(cls, v):
        if v is not None and (v < 1.0 or v > 10.0):
            raise ValueError("score must be between 1.0 and 10.0")
        return v

    @validator("passage")
    def passage_length(cls, v):
        if v is not None:
            word_count = len(v.split())
            if word_count < _MIN_PASSAGE_WORDS:
                raise ValueError(f"passage must be at least {_MIN_PASSAGE_WORDS} words")
            if word_count > _MAX_PASSAGE_WORDS:
                raise ValueError(f"passage must be at most {_MAX_PASSAGE_WORDS} words")
        return v


class CalibrationExampleResponse(BaseModel):
    id: str = Field(alias="_id")
    passage: str
    dimension: EvalDimension
    score: float
    annotation: str
    provenance: Provenance
    genre: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    embedding_id: Optional[str] = None

    class Config:
        populate_by_name = True


# --- EditorialRule ---


class EditorialRuleCreate(BaseModel):
    rule: str
    dimension: EvalDimension
    rule_type: RuleType
    penalty_points: Optional[float] = None
    scope: RuleScope
    examples: List[str] = []
    active: bool = True
    # Orthogonal to rule_type: a hard style constraint reaches the Writer's
    # draft-side prompt as a non-negotiable guardrail (GW3 Phase 2, Table Read).
    hard_constraint: bool = False

    @validator("penalty_points", always=True)
    def deduction_needs_penalty(cls, v, values):
        if values.get("rule_type") == RuleType.DEDUCTION and v is None:
            raise ValueError("penalty_points is required for deduction rules")
        return v


class EditorialRuleUpdate(BaseModel):
    rule: Optional[str] = None
    dimension: Optional[EvalDimension] = None
    rule_type: Optional[RuleType] = None
    penalty_points: Optional[float] = None
    scope: Optional[RuleScope] = None
    examples: Optional[List[str]] = None
    active: Optional[bool] = None
    hard_constraint: Optional[bool] = None


class EditorialRuleResponse(BaseModel):
    id: str = Field(alias="_id")
    rule: str
    dimension: EvalDimension
    rule_type: RuleType
    penalty_points: Optional[float] = None
    scope: RuleScope
    examples: List[str] = []
    active: bool
    hard_constraint: bool = False
    created_at: datetime
    updated_at: datetime
    embedding_id: Optional[str] = None

    class Config:
        populate_by_name = True
