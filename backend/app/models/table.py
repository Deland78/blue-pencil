"""Table (desk) turn models — GW3 Phase 1 "The Desk". MongoDB: table_turns.

The desk is the manuscript's conversation surface. Its durable transcript is the
``table_turns`` collection: one document per turn, ordered by an ATOMIC per-project
``seq`` (allocated from a ``table_meta`` $inc counter — an atomic per-project
counter — so two concurrent appends never share a seq).

Phase-1 scope is deliberately narrow: the only turn ``kind`` values are ``text``
and ``divider``. Later phases add richer kinds (proposal/letter/fact/riff/receipt)
— DO NOT add them here. Likewise only the author actually appends this phase; the
``speaker`` Literal already names editor/writer/system so the persisted shape is
forward-stable, but the service only writes ``author`` turns.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.services.table_citations import CITABLE_DOCS

# Cap on the number of continuation blocks a single ``append_proposal`` may carry
# (continue-from-here). Keeps a runaway generation from proposing a novel in one
# slip; the generation leg also validates non-empty (Task 2).
MAX_APPEND_BLOCKS = 12

# Per-field size caps shared by the payload models AND the generation envelope
# validators (P3 review C4): the envelope enforces the SAME limits inside the
# bounded-retry loop, so an oversize model reply becomes a retry / honest
# system-error turn — never a post-bill ValueError at persist time.
MAX_SPAN_TEXT_CHARS = 20000     # proposal matched_text / new_text
MAX_APPEND_BLOCK_CHARS = 8000   # one continuation paragraph

# The lifecycle states a decideable slip (proposal / append_proposal) moves through.
ProposalState = Literal["pending", "applied", "declined", "superseded"]
# The gate states a canon-fact / voice-anchor slip mirrors from its queue row.
GateState = Literal["proposed", "approved", "rejected"]


def _utc() -> datetime:
    """Aware-UTC now at MILLISECOND precision. BSON stores datetimes with only
    millisecond resolution, so truncating here makes the POST echo (the in-memory
    model) round-trip bit-identical to the value later read back from Mongo — the
    two paths emit the same ISO string."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


class TableQuote(BaseModel):
    """A quote chip pinned to a desk message: a span brought from a document to
    the table. ``extra='forbid'`` so a malformed chip (unknown field, missing or
    null ``text``, wrong type) is a 422 at the API boundary — never a 500, never
    a stored malformed row. The stored/wire shape is exactly ``{doc, block_id,
    text}``."""

    model_config = ConfigDict(extra="forbid")

    doc: str = Field(max_length=100)
    block_id: Optional[str] = Field(default=None, max_length=200)
    text: str = Field(max_length=2000)


class TableCitation(BaseModel):
    """A validated citation surfaced from an AI desk turn — a reference into one
    of the citable galley documents. ``doc`` is constrained to the ONE
    :data:`table_citations.CITABLE_DOCS` registry (shared with the marker
    validator), so a persisted citation can never name a document the galley
    can't resolve. ``extra='forbid'`` rejects any stray field."""

    model_config = ConfigDict(extra="forbid")

    doc: Literal[*CITABLE_DOCS]
    ref_id: str


# --- Phase 3: typed payloads per structured turn kind ------------------------
#
# Each structured turn kind (proposal/append_proposal/letter/fact/anchor) carries
# a validated payload. ``extra='forbid'`` makes any stray/unknown field a hard
# reject at :func:`table_service.append_ai_turn` (never a stored malformed row).
# Text/divider turns keep the opaque free-dict payload (no model here). Fields
# set only AFTER a decision (``decided_at``/``applied_span``/…) are Optional so
# the SAME model validates the creation shape and would re-validate a decided
# row; storage uses ``exclude_none`` so a pending slip carries no null noise.


class DecidablePayload(BaseModel):
    """Base for slip payloads that move through a decision lifecycle
    (proposal / append_proposal / fact / anchor). Carries the two fields every
    decideable slip shares — ``state`` (each subclass narrows it to its own
    family's Literal; the proposal-family and gate-family enums differ, so this
    base intentionally leaves it as ``str``) and ``decided_at`` — plus the shared
    ``extra='forbid'`` config. Non-decideable slips (letter) do NOT inherit."""

    model_config = ConfigDict(extra="forbid")

    state: str
    decided_at: Optional[datetime] = None


class ProposalPayload(DecidablePayload):
    """A Writer span-diff slip: apply ``new_text`` over ``[start,end)`` of
    ``block_id`` (resolved via ``resolve_anchor`` at creation)."""

    label: str = Field(max_length=200)
    block_id: str = Field(max_length=200)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    matched_text: str = Field(max_length=MAX_SPAN_TEXT_CHARS)
    new_text: str = Field(max_length=MAX_SPAN_TEXT_CHARS)
    state: ProposalState = "pending"
    reply_to: int
    # decision-time fields (set by decide_proposal via a direct update):
    applied_span: Optional[dict] = None
    superseded_by: Optional[int] = None  # seq of the revising proposal
    stale: Optional[bool] = None  # set true when an accept hit a moved anchor

    @model_validator(mode="after")
    def _end_after_start(self):
        if self.end < self.start:
            raise ValueError("proposal end must be >= start")
        return self


class AppendProposalPayload(DecidablePayload):
    """A continue-from-here slip: append ``new_blocks`` (paragraph strings) to the
    manuscript end. Non-empty and capped at :data:`MAX_APPEND_BLOCKS`."""

    label: str = Field(max_length=200)
    new_blocks: List[str] = Field(min_length=1, max_length=MAX_APPEND_BLOCKS)
    state: ProposalState = "pending"
    reply_to: int
    appended_ids: Optional[List[str]] = None  # block ids created on accept
    superseded_by: Optional[int] = None

    @model_validator(mode="after")
    def _block_size_cap(self):
        for b in self.new_blocks:
            if len(b) > MAX_APPEND_BLOCK_CHARS:
                raise ValueError(
                    f"append block exceeds {MAX_APPEND_BLOCK_CHARS} chars"
                )
        return self


class LetterPayload(BaseModel):
    """An editorial-letter delivery slip pointing at the persisted review.

    ``hook`` (the letter's opening excerpt) and ``note_counts`` (severity ->
    count) are written AT CREATION (P3 review G) so the delivery card renders
    without fetching the full review — the full fetch happens only on Expand."""

    model_config = ConfigDict(extra="forbid")

    review_id: str = Field(max_length=200)
    hook: Optional[str] = Field(default=None, max_length=500)
    note_counts: Optional[dict] = None


class FactPayload(DecidablePayload):
    """A proposed-canon-fact slip mirroring the canon queue row's decision state."""

    fact_id: str = Field(max_length=200)
    state: GateState = "proposed"


class AnchorPayload(DecidablePayload):
    """A proposed-voice-anchor slip mirroring the anchor queue row's state."""

    anchor_id: str = Field(max_length=200)
    state: GateState = "proposed"


# The lifecycle states a riff pitch moves through — its OWN family (Take converts
# it to a proposal; Decline/Steer settle it), distinct from proposal/gate enums.
RiffPitchState = Literal["pending", "taken", "declined", "superseded"]


class RiffPayload(BaseModel):
    """An informational riff leg turn (an editor or writer leg of a riff segment).
    No decisions ride it — it's a persisted line in the nested exchange. Its
    ``(reply_to, segment, leg)`` triple is the retry checkpoint key (a speaker
    appears twice per segment, so ``find_reply`` can't checkpoint a riff leg)."""

    model_config = ConfigDict(extra="forbid")

    reply_to: int             # the author turn that started the riff (root)
    segment: int = Field(ge=1)  # 1-based; a steer increments it
    leg: int = Field(ge=1)      # 1-based within the segment (1=editor, 2=writer, …)


class RiffPitchPayload(DecidablePayload):
    """A pitch slip — the decideable outcome of a riff segment. Take converts it
    into a normal Phase-3 proposal (``proposal_seq`` back-links the receipt);
    Decline/Steer settle it. All pitches of a segment come from ONE provider call
    and share ONE ledger row, so that row's outcome is sticky (Binding 4)."""

    label: str = Field(max_length=200)
    text: str = Field(max_length=MAX_SPAN_TEXT_CHARS)
    reply_to: int
    segment: int = Field(ge=1)
    state: RiffPitchState = "pending"
    proposal_seq: Optional[int] = None  # set on take → the generated proposal seq
    # Idempotent fan-out keys (Group A): the pitch's 0-based index within the
    # segment's validated set and that set's size. The pitches leg persists the
    # whole set atomically as an envelope FIRST, then fans out one turn per index
    # — a retry heals only the missing (reply_to, segment, pitch_index) rows,
    # never re-billing. Optional so pre-A pitch rows still validate.
    pitch_index: Optional[int] = Field(default=None, ge=0)
    count: Optional[int] = Field(default=None, ge=1)


class ContinuityTurnPayload(BaseModel):
    """A read-only crosscheck result slip (GW 3.4 PR 2, D5).

    Carries the checked fact's identity, the crosscheck ``outcome``, and the raw
    continuity ``report`` so the ``ContinuitySlip`` card renders the per-flag
    detail WITHOUT a fetch. No decisions ride it — the slip is delegated
    read-only (chat resolution rides the existing thread machinery)."""

    model_config = ConfigDict(extra="forbid")

    fact_id: str = Field(max_length=200)
    fact_text: str = Field(default="", max_length=MAX_SPAN_TEXT_CHARS)
    outcome: Literal["conflicts", "clean", "skipped_short", "skipped_gone"]
    report: dict = Field(default_factory=dict)


# kind -> payload model. A kind absent here (text/divider) keeps its free dict.
PAYLOAD_MODELS = {
    "proposal": ProposalPayload,
    "append_proposal": AppendProposalPayload,
    "letter": LetterPayload,
    "fact": FactPayload,
    "anchor": AnchorPayload,
    "riff": RiffPayload,
    "riff_pitch": RiffPitchPayload,
    "continuity": ContinuityTurnPayload,
}


def validate_turn_payload(kind: str, payload: Optional[dict]) -> dict:
    """Validate + normalize a turn payload for its ``kind``.

    For a structured kind, runs the payload through its per-kind model and returns
    the normalized dict (``exclude_none`` — pending slips carry no null noise). A
    bad shape raises ``ValueError`` (the service surface's contract — the router
    turns it into a 422). For text/divider (no registered model) the payload is
    passed through unchanged (opaque free dict)."""
    model = PAYLOAD_MODELS.get(kind)
    if model is None:
        return dict(payload or {})
    try:
        return model(**(payload or {})).model_dump(exclude_none=True)
    except ValidationError as exc:
        raise ValueError(f"invalid {kind} payload: {exc}") from exc


class TableTurn(BaseModel):
    """One desk turn. The ``id`` IS Mongo's ``_id`` (a uuid hex string — no
    ObjectId), so a stored turn round-trips as ``id`` with nothing an encoder can
    choke on. ``quotes`` are plain dicts of shape
    ``{doc: str, block_id: str|None, text: str}`` (the chips pinned to a message);
    the service caps their count and per-quote length."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default_factory=lambda: uuid4().hex, alias="_id")
    project_id: str
    seq: int
    speaker: Literal["author", "editor", "writer", "system"]
    kind: Literal[
        "text", "divider",
        # Phase 3 "The Slips" — structured artifacts (payload validated per kind
        # at append_ai_turn via PAYLOAD_MODELS). ``receipt`` stays reserved-unused
        # (a decided proposal collapses to a receipt as a RENDER state, not a row).
        "proposal", "append_proposal", "letter", "fact", "anchor",
        # Phase 4 "The Riff" — a nested Editor↔Writer exchange. ``riff`` turns are
        # informational legs; ``riff_pitch`` turns are decideable slips.
        "riff", "riff_pitch",
        # GW 3.4 crosscheck (PR 2) — a read-only continuity result slip from the
        # canon.crosscheck job (payload validated by ContinuityTurnPayload).
        "continuity",
    ]
    text: str
    quotes: List[dict] = Field(default_factory=list)
    # AI-turn provenance (Phase 2, the table.turn pipeline). ``citations`` are the
    # validated ``{doc, ref_id}`` entries surfaced from an AI reply; ``ledger_entry_id``
    # ties the turn to its billed provider call; ``job_id`` ties it to the job that
    # produced it. Author turns leave all three at their empty defaults.
    citations: List[dict] = Field(default_factory=list)
    ledger_entry_id: Optional[str] = None
    job_id: Optional[str] = None
    addressed: Optional[Literal["editor", "writer", "both"]] = None
    # Opaque per-turn metadata (Phase 2 retry lifecycle). AI turns carry
    # ``{"reply_to": <author seq>}`` so a retried job can checkpoint which legs
    # already replied; a durable-failure ``system`` turn carries
    # ``{"error": True, "reply_to": <author seq>}``. Author turns leave it empty.
    payload: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utc)
