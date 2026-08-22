from __future__ import annotations
from datetime import datetime, timezone
from enum import Enum
from typing import List, Literal
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, Field
from app.models.document import Block   # reuse — origin/job_id carry attribution


class BeatStatus(str, Enum):
    IDEA = "idea"
    DRAFTED = "drafted"
    DONE = "done"   # advisory only (FDD §2.4)


class Beat(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    title: str
    summary: str = ""
    status: BeatStatus = BeatStatus.IDEA
    order: int = 0
    kind: Literal["scene", "beat"] = "beat"   # Outline two-level (GW3.5); legacy
    #                                           rows were story beats -> default
    expanded_job_ids: List[str] = []      # expand jobs that drafted from this beat


class ConceptDoc(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: str = Field(default_factory=lambda: uuid4().hex, alias="_id")
    project_id: str
    kind: str = "concept"                 # a SECOND document per project, kind != manuscript
    blocks: List[Block] = []              # crystallized concept text; origin=ai_draft when AI-made
    beats: List[Beat] = []
    # GW 3.8: opaque BlockNote document JSON for the free-form outline. Stored raw
    # (not modeled per-block) — the outline is planning scaffolding, last-write-wins,
    # no version history. Independent of the legacy `beats` array (fresh start).
    outline_blocks: List[dict] = Field(default_factory=list)
    source_session_ids: List[str] = []    # transcript back-links, one per crystallize run (DM4)
    version_count: int = 0                # display cache: highest version number (GW3.3, spec §3.1)
    word_count: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def split_paragraphs(text: str) -> List[str]:
    """Split text into clean paragraphs with no embedded newlines.

    Splits on blank lines/newlines, strips each paragraph, and drops empties.
    This is the no-`\\n` splitter that crystallize/expand reuse — §6's rule is
    that no `\\n` may ever land in Block.text.
    """
    if not text:
        return []
    raw_paragraphs = text.splitlines()
    paragraphs: List[str] = []
    current: List[str] = []
    for line in raw_paragraphs:
        stripped = line.strip()
        if stripped:
            current.append(stripped)
        else:
            if current:
                paragraphs.append(" ".join(current))
                current = []
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs
