"""Voice anchor models (Phase 5, docs/fdd.md §2.8). MongoDB: voice_anchors.

Design rules (mirror canon's queue-gated fact lifecycle, Phase 3):
- Anchors are a guarded state machine: approve/reject only from ``proposed``;
  retire only from ``approved``. Nothing auto-approves (roadmap standing rule).
- MANUAL anchors (writer-pasted prose) are created ``approved`` — the text is
  the writer's own; only the one-line ``digest`` is model-derived. SYSTEM
  anchors (proposed from recent drafts) are created ``proposed`` and must pass
  the Voice rail queue before they inject into any prompt.
- Only ``approved`` anchors ever enter a context pack; ``proposed``/``retired``
  never do (the review/expand injectors filter on status — §2).
- ``order`` gives the writer a stable, reorderable list (FDD §2.8 "ordered
  list of prose samples").
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def _utc() -> datetime:
    return datetime.now(timezone.utc)


class AnchorSource(str, Enum):
    MANUAL = "manual"        # writer pasted the passage
    PROPOSED = "proposed"    # voice.propose derived it from recent drafts


class AnchorStatus(str, Enum):
    PROPOSED = "proposed"    # awaiting the Voice rail queue (system anchors only)
    APPROVED = "approved"    # live: eligible for injection + disclosure
    RETIRED = "retired"      # withdrawn; kept for audit, never injected
    REJECTED = "rejected"    # queue-rejected proposal; kept for audit


class VoiceAnchor(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: uuid4().hex, alias="_id")
    project_id: str
    text: str                             # the prose sample (the writer's voice)
    digest: str = ""                      # one-line model-derived style digest
    source: AnchorSource = AnchorSource.MANUAL
    status: AnchorStatus = AnchorStatus.APPROVED   # overridden to PROPOSED for system anchors
    order: int = 0                        # writer-facing ordering
    # Provenance: the source draft span a proposed anchor was lifted from
    # (FDD §2.8 "proposed from your recent drafts"). None for manual.
    source_version: Optional[int] = None
    source_quote: Optional[str] = None
    # The ledger entry for the digest/proposal provider call (Phase-2/3 pattern:
    # queue decisions append an outcome event to it). None for a manual anchor
    # whose digest generation failed / was skipped.
    ledger_entry_id: Optional[str] = None
    # Queue-rejection context (mirrors CanonFact.rejection_reason): set by
    # reject_anchor when the writer gives a reason; None otherwise, and absent
    # from every pre-Phase-5 doc (old docs deserialize unchanged).
    rejection_reason: Optional[str] = None
    created_at: datetime = Field(default_factory=_utc)
    updated_at: datetime = Field(default_factory=_utc)
