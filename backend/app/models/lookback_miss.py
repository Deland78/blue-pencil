"""Pydantic models for lookback learning loop — miss tracking."""
from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class MissCategory(str, Enum):
    ENTITY_ERROR = "entity_error"
    TIMELINE_ERROR = "timeline_error"
    FORESHADOWING_ERROR = "foreshadowing_error"
    KNOWLEDGE_ERROR = "knowledge_error"


class LookbackMissCreate(BaseModel):
    project_id: str = Field(min_length=1)
    chapter_number: int = Field(ge=1)
    error_description: str = Field(min_length=1)
    what_was_missed: str = Field(min_length=1)
    what_should_have_been_caught: str = Field(min_length=1)
    category: MissCategory


class LookbackMissResponse(BaseModel):
    id: str = Field(alias="_id")
    project_id: str
    chapter_number: int
    error_description: str
    what_was_missed: str
    what_should_have_been_caught: str
    category: MissCategory
    reflected: bool
    created_at: datetime

    class Config:
        populate_by_name = True
