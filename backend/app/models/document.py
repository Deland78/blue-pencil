"""Manuscript documents + versions (Phase 1, FDD §2.2/§2.7/§6)."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BlockType(str, Enum):
    PARAGRAPH = "paragraph"
    HEADING = "heading"


class Origin(str, Enum):
    WRITER = "writer"
    AI_DRAFT = "ai_draft"   # produced by an AI draft/generate job
    AI_EDIT = "ai_edit"     # produced by an AI edit/fix job
    # legacy stored value "ai" coerces to AI_DRAFT — see Block._coerce_legacy_ai


class Block(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    type: BlockType = BlockType.PARAGRAPH
    origin: Origin = Origin.WRITER
    text: str = ""
    level: Optional[int] = Field(default=None, ge=1, le=3)      # headings only (1-3)
    job_id: Optional[str] = None                                # AI call that produced this block

    @field_validator("origin", mode="before")
    @classmethod
    def _coerce_legacy_ai(cls, v):
        """Un-migrated documents stored ``origin="ai"``; map it to AI_DRAFT so
        reads never crash before the live migration runs later in Phase 2."""
        if v == "ai":
            return Origin.AI_DRAFT.value
        return v


class ManuscriptDoc(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: uuid4().hex, alias="_id")
    project_id: str
    kind: str = "manuscript"         # one manuscript per project in Phase 1
    blocks: List[Block] = []
    version_count: int = 0           # highest snapshot number so far
    word_count: int = 0              # derived on save
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class VersionKind(str, Enum):
    MANUAL = "manual"        # writer pressed Snapshot
    RESTORE = "restore"      # created by restoring an older version
    IMPORT = "import"        # created by the chapters migration
    AUTO = "auto"            # rolling auto-snapshot (GW3 P0 U2 data-safety)


class DocVersion(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: uuid4().hex, alias="_id")
    document_id: str
    project_id: str
    number: int                      # 1-based, strictly increasing per document
    name: str                        # "v3 — relay scene added"
    kind: VersionKind = VersionKind.MANUAL
    blocks: List[Block]
    word_count: int
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("number")
    @classmethod
    def _positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("version number is 1-based")
        return v
