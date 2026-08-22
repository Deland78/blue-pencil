"""Canon fact models (Story Bible 2.0). MongoDB collection: canon_facts.

Design rules:
- Mongo is the source of truth; the retrieval layer (canon block / deferred Chroma) sees APPROVED facts only.
- Facts are immutable once decided: edits create a new fact that `supersedes`
  the old one (old fact -> status=retired, superseded_by set). Full audit trail.
- `text` is one human-readable sentence. Never JSON blobs (the old bible's sin).
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


class EntityType(str, Enum):
    CHARACTER = "character"
    LOCATION = "location"
    OBJECT = "object"
    WORLD_RULE = "world_rule"
    TIMELINE_EVENT = "timeline_event"
    RELATIONSHIP = "relationship"
    PLOT_THREAD = "plot_thread"
    STYLE_GUARDRAIL = "style_guardrail"
    OTHER = "other"


class FactStatus(str, Enum):
    PROPOSED = "proposed"    # in the review queue
    APPROVED = "approved"    # canon; rendered into the prompt block
    REJECTED = "rejected"    # writer said no; kept for extraction tuning
    RETIRED = "retired"      # superseded or manually retired; not indexed


class Importance(str, Enum):
    CRITICAL = "critical"
    NORMAL = "normal"
    MINOR = "minor"


class SourceKind(str, Enum):
    CONCEPT = "concept"
    DRAFT = "draft"
    MANUAL = "manual"              # writer typed it in
    CONTINUITY = "continuity"      # produced by a continuity check
    MIGRATION = "migration"        # imported from the legacy story_bible array


class FactSource(BaseModel):
    kind: SourceKind
    ref: str = ""                  # e.g. "manuscript:v4:p14", "concept:684f...", "legacy:story_bible[17]"
    quote: str = ""                # verbatim supporting text, <= 400 chars

    @field_validator("quote")
    @classmethod
    def _clip_quote(cls, v: str) -> str:
        return v[:400]


class CanonFact(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    project_id: str
    entity_type: EntityType
    entity_name: Optional[str] = None   # canonical display name ("Mina Park")
    entity_slug: Optional[str] = None   # normalized ("mina-park"); set by service
    text: str                           # the fact, human-readable prose
    status: FactStatus = FactStatus.PROPOSED
    importance: Importance = Importance.NORMAL
    # Extraction anchoring (Task 4): False when the model's supporting quote was
    # not found verbatim in the source text — the fact is still PROPOSED but the
    # queue UI badges it as unverified. True for manual/migration facts.
    quote_verified: bool = True
    # Scene-scoping: fact is true FROM this scene/chapter onward (None = from
    # the beginning). Used by "what is true as of scene N" queries.
    effective_from: Optional[int] = None
    source: FactSource
    supersedes: Optional[str] = None    # fact id this replaces
    superseded_by: Optional[str] = None
    dedupe_hint: Optional[str] = None   # set at proposal time: id of the most similar approved fact
    # Extraction provenance (Task 9.5): the ledger entry id of the AI call that
    # proposed this fact. approve_fact/reject_fact append an outcome event to it
    # so the ledger records the decision. None for manual/migration facts.
    ledger_entry_id: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    decided_at: Optional[datetime] = None   # when approved/rejected/retired
    imported_raw: Optional[dict] = None     # migration only: original legacy item

    @field_validator("text")
    @classmethod
    def _text_nonempty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("fact text must be non-empty")
        if v.startswith("{") and v.endswith("}"):
            raise ValueError("fact text must be prose, not a JSON blob")
        return v


class CanonAnswer(BaseModel):
    """Ask-the-canon response: every sentence backed by cited fact ids."""
    answer: str
    cited_fact_ids: List[str]
    in_canon: bool                      # False => "not in canon" honest answer


class ContinuityFlag(BaseModel):
    """One contradiction found by the verifier."""
    fact_id: str
    fact_text: str
    draft_quote: str                    # verbatim from the checked text
    explanation: str
    severity: str = "clear"             # "clear" (auto-repairable) | "ambiguous" (writer decides)


class ContinuityReport(BaseModel):
    facts_checked: int
    flags: List[ContinuityFlag] = []
    repairs_applied: List[str] = []     # fact_ids repaired (diffs stored with the job)
    ambiguous: List[ContinuityFlag] = []
