"""Desk transcript persistence — GW3 Phase 1 "The Desk", Task 1.

The durable data layer for the desk over the ``table_turns`` collection: the
author's messages (later phases add editor/writer/system turns) ordered by an
ATOMIC per-project ``seq``. This is a PURE data layer — NO provider calls, NO job
logic.

Design rules:

- **Seq is atomic.** :func:`_next_seq` is a ``find_one_and_update`` $inc on a
  per-project ``table_meta`` counter returning the POST-increment value (upsert,
  ``ReturnDocument.AFTER`` — BEFORE would return ``None`` on the upserting first
  call). Every append draws its seq from here — never a read-then-write — so the
  monotonic-order invariant survives concurrency (an atomic ``$inc`` counter
  per project).
- **Unique (project_id, seq).** A unique index (registered in ``core/database.py``)
  backstops the counter. Should a seq ever collide (counter/index skew), the
  insert raises ``DuplicateKeyError`` and :func:`append_author_turn` re-allocates
  and retries, bounded — mirroring the Phase-0 ``_insert_version_with_retry`` idiom.

Sync PyMongo throughout — every function is a plain ``def``.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import List, Optional
from uuid import uuid4

from pydantic import ValidationError
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.database import db
from app.models.table import TableCitation, TableTurn, validate_turn_payload

logger = logging.getLogger(__name__)

COLLECTION = "table_turns"
META_COLLECTION = "table_meta"
RIFF_ENV_COLLECTION = "table_riff_envelopes"

MAX_QUOTES = 8
MAX_QUOTE_CHARS = 2000
DEFAULT_LIST_LIMIT = 200

# Bounded retry on a (project_id, seq) collision — the unique index backstops the
# atomic counter; a collision (counter/index skew) re-allocates and retries.
_SEQ_INSERT_RETRIES = 5


def _coll():
    return db.db[COLLECTION]


def _meta():
    return db.db[META_COLLECTION]


def _public(doc: Optional[dict]) -> Optional[dict]:
    """Normalize a stored turn for return: Mongo's string ``_id`` becomes the
    public ``id`` (the id IS the _id — a uuid hex, no ObjectId to leak)."""
    if doc is None:
        return None
    doc = dict(doc)
    if "_id" in doc:
        doc["id"] = doc.pop("_id")
    # Mongo returns NAIVE datetimes (BSON drops tzinfo). Re-attach UTC so the POST
    # echo path (aware, from the model default) and the GET/list read-back path
    # emit an identical aware-UTC ISO string.
    ca = doc.get("created_at")
    if isinstance(ca, datetime) and ca.tzinfo is None:
        doc["created_at"] = ca.replace(tzinfo=timezone.utc)
    return doc


def _next_seq(project_id: str) -> int:
    """THE atomic per-project seq counter: $inc ``turn_seq`` on the project's
    ``table_meta`` doc and return the POST-increment value (1-based). A single
    atomic write — never a read-then-write — so two concurrent appends can never
    share a seq. ``upsert`` creates the counter on first use; ``AFTER`` is required
    because an upserting ``BEFORE`` returns ``None`` when it creates the doc."""
    doc = _meta().find_one_and_update(
        {"_id": project_id},
        {"$inc": {"turn_seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["turn_seq"])


def _validate(text: str, quotes: List[dict]) -> None:
    """Reject a malformed author turn with a clear ``ValueError`` before any
    write: non-empty text, at most :data:`MAX_QUOTES` chips, each quote text at
    most :data:`MAX_QUOTE_CHARS` chars."""
    if not text or not text.strip():
        raise ValueError("turn text is required (blank/whitespace-only rejected)")
    if len(quotes) > MAX_QUOTES:
        raise ValueError(f"at most {MAX_QUOTES} quote chips (got {len(quotes)})")
    for q in quotes:
        qt = q.get("text", "") if isinstance(q, dict) else ""
        if len(qt) > MAX_QUOTE_CHARS:
            raise ValueError(
                f"quote text capped at {MAX_QUOTE_CHARS} chars (got {len(qt)})"
            )


def append_author_turn(project_id: str, text: str, quotes: Optional[List[dict]] = None,
                       addressed: Optional[str] = None,
                       request: Optional[dict] = None,
                       payload_extra: Optional[dict] = None,
                       context_doc: Optional[str] = None) -> dict:
    """Append an author message to the desk transcript and return the stored turn.

    Speaker is always ``author``, kind always ``text``. ``seq`` is drawn atomically
    from :func:`_next_seq`. The insert is guarded by the unique ``(project_id, seq)``
    index; on the rare ``DuplicateKeyError`` (counter/index skew) the seq is
    re-allocated and the insert retried, bounded, before raising. Raises
    ``ValueError`` on blank text or quote-cap violations.

    ``request`` (Phase 3) is a structured slip request — ``{"mode": "proposal"
    |"append"|"revise", ...}`` — stored under ``payload.request`` so the
    ``table.turn`` pipeline routes the Writer leg through proposal generation
    (:mod:`table_proposals`) instead of a prose reply.
    """
    quotes = list(quotes or [])
    _validate(text, quotes)
    payload: dict = {"request": dict(request)} if request else {}
    if payload_extra:
        # Phase 4: a riff steer turn carries ``riff_steer: {root}`` alongside (or
        # instead of) a request — merged here so the author turn stays one insert.
        payload.update(payload_extra)
    if context_doc:
        # GW3.5: the galley doc the writer was in at send-time; run_table_turn
        # reads it to load the concept context doc-aware. Absent → manuscript.
        payload["context_doc"] = context_doc

    last_err: Optional[DuplicateKeyError] = None
    for _ in range(_SEQ_INSERT_RETRIES):
        seq = _next_seq(project_id)
        turn = TableTurn(
            project_id=project_id,
            seq=seq,
            speaker="author",
            kind="text",
            text=text,
            quotes=quotes,
            addressed=addressed,
            payload=payload,
        )
        stored = turn.model_dump(by_alias=True)
        try:
            _coll().insert_one(stored)
            return _public(stored)
        except DuplicateKeyError as err:  # seq collided — re-allocate and retry
            last_err = err
    raise last_err  # bounded retries exhausted


def reserve_seq(project_id: str) -> int:
    """Reserve the next atomic ``seq`` for a project, WITHOUT persisting a turn.

    The ``table.turn`` pipeline reserves the AI turn's seq at TURN START (the
    ``turn start`` SSE event carries it) and persists the turn later. The
    reservation draws from the atomic ``find_one_and_update`` $inc, so two
    concurrent callers ALWAYS get distinct seqs.

    Self-heal for counter/index skew: unlike :func:`append_author_turn`, this
    hands out a seq WITHOUT immediately inserting under it, so a behind counter
    (e.g. the ``table_meta`` doc was deleted/reset while turns still exist) would
    otherwise hand back a seq that already belongs to a stored turn — a collision
    the caller only discovers later, mid-turn, when it tries to persist. So we
    check here, BEFORE any provider call: if the drawn seq already exists, fast-
    forward the counter to the project's current max seq (so the next $inc lands
    strictly above every stored turn) and retry, bounded.
    """
    for _ in range(_SEQ_INSERT_RETRIES):
        seq = _next_seq(project_id)
        if _coll().find_one({"project_id": project_id, "seq": seq}) is None:
            return seq
        # Skew: the counter is behind stored turns. Fast-forward it to the
        # current max seq so the next $inc lands above it, then retry.
        top = _coll().find_one({"project_id": project_id}, sort=[("seq", -1)])
        max_seq = int(top["seq"]) if top else seq
        _meta().update_one(
            {"_id": project_id}, {"$set": {"turn_seq": max_seq}}, upsert=True
        )
    raise RuntimeError(
        f"reserve_seq: could not obtain a free seq for {project_id!r} after "
        f"{_SEQ_INSERT_RETRIES} attempts (counter/index skew unresolved)"
    )


def append_ai_turn(project_id: str, seq: int, speaker: str, text: str,
                   citations: Optional[List[dict]] = None,
                   quotes: Optional[List[dict]] = None,
                   ledger_entry_id: Optional[str] = None,
                   job_id: Optional[str] = None, kind: str = "text",
                   payload: Optional[dict] = None) -> dict:
    """Persist an AI turn (editor/writer/system) at a PRE-RESERVED ``seq``.

    Unlike :func:`append_author_turn`, the ``seq`` is NOT redrawn here — the
    pipeline already reserved it via :func:`reserve_seq` at turn start (and
    announced it on the SSE stream), so the persisted turn must carry that exact
    value. ``speaker`` must be one of ``editor``/``writer``/``system`` (an author
    turn goes through :func:`append_author_turn`); anything else raises
    ``ValueError``.

    A ``DuplicateKeyError`` on the reserved seq is RAISED, never retried: the
    atomic counter already guarantees distinct seqs, so a collision on a reserved
    value is a real bug (double-persist / counter corruption), not the benign
    counter/index skew that :func:`append_author_turn` re-allocates around.
    """
    if speaker not in {"editor", "writer", "system"}:
        raise ValueError(
            f"append_ai_turn speaker must be editor/writer/system (got {speaker!r})"
        )
    # Every citation is validated through TableCitation (doc constrained to the
    # CITABLE_DOCS registry, extra fields forbidden) before it can be persisted —
    # a malformed/unknown-doc citation is a ValueError here, never a stored row.
    try:
        clean_citations = [
            TableCitation(**c).model_dump() for c in (citations or [])
        ]
    except (ValidationError, TypeError) as exc:
        raise ValueError(f"invalid table citation: {exc}") from exc
    # Structured turn kinds (proposal/append_proposal/letter/fact/anchor) validate
    # + normalize their payload here; a bad shape is a ValueError before any write.
    # Text/divider keep the opaque free dict.
    clean_payload = validate_turn_payload(kind, payload)
    turn = TableTurn(
        project_id=project_id,
        seq=seq,
        speaker=speaker,
        kind=kind,
        text=text,
        quotes=list(quotes or []),
        citations=clean_citations,
        ledger_entry_id=ledger_entry_id,
        job_id=job_id,
        payload=clean_payload,
    )
    stored = turn.model_dump(by_alias=True)
    _coll().insert_one(stored)  # DuplicateKeyError propagates — a reserved-seq collision is a bug
    return _public(stored)


def _now() -> datetime:
    """Aware-UTC now for decision stamps (millisecond precision matches _utc)."""
    now = datetime.now(timezone.utc)
    return now.replace(microsecond=(now.microsecond // 1000) * 1000)


# Kinds that carry a decideable ``payload.state`` lifecycle.
_DECIDEABLE_KINDS = ["proposal", "append_proposal"]


def claim_proposal(project_id: str, seq: int, set_fields: dict,
                   expected_states=("pending",),
                   return_after: bool = False) -> Optional[dict]:
    """Atomically claim a decideable slip: conditionally ``$set`` ``set_fields``
    on the turn at ``(project_id, seq)`` IFF its ``payload.state`` is currently one
    of ``expected_states`` and its kind is decideable (proposal/append_proposal).

    This is the reviews TOCTOU-race claim pattern: a single ``find_one_and_update``
    so two concurrent decisions (accept vs decline vs revise) can never both win —
    exactly one matches the filter, the other matches nothing and gets ``None``
    (the router turns that into a 409). Returns the PRE-update turn by default
    (the caller reads the original payload it just claimed) or the POST-update
    turn with ``return_after=True`` (review M: the decision endpoints respond
    with it directly, no trailing re-fetch)."""
    doc = _coll().find_one_and_update(
        {
            "project_id": project_id,
            "seq": seq,
            "kind": {"$in": _DECIDEABLE_KINDS},
            "payload.state": {"$in": list(expected_states)},
        },
        {"$set": set_fields},
        return_document=(ReturnDocument.AFTER if return_after
                         else ReturnDocument.BEFORE),
    )
    return _public(doc)


# Informational turns (chat legs + the editorial letter) that gain a `dismissed`
# lifecycle in Phase 5. The dismiss claim is filtered on BOTH speaker and kind so
# it captures exactly editor/writer prose + the editor's letter (Binding 10).
_DISMISSABLE_SPEAKERS = ["editor", "writer"]
_DISMISSABLE_KINDS = ["text", "letter"]


def claim_turn_dismissed(project_id: str, seq: int) -> Optional[dict]:
    """Atomically claim an INFORMATIONAL turn as ``dismissed`` (Phase 5, Binding 10).

    Filtered on ``speaker ∈ {editor, writer}`` AND ``kind ∈ {text, letter}`` AND
    not already dismissed — so it flips exactly the two chat legs (editor/writer
    prose) and the editor's letter, and NOTHING else. It deliberately EXCLUDES
    author turns (``speaker="author", kind="text"``), system error turns
    (``speaker="system", kind="text"``), and every slip kind
    (proposal/append_proposal/fact/anchor/riff/riff_pitch): those are not
    dismissable. A single ``find_one_and_update`` so a double-dismiss can't both
    win — the second call matches nothing and returns ``None`` (the router maps
    that to 409 if the turn exists / 404 if it isn't dismissable). Returns the
    POST-update (dismissed) turn, or ``None``. This ``payload.state`` — NOT the
    best-effort/possibly-null ledger row — is the source of truth for the 409 gate
    and the UI."""
    doc = _coll().find_one_and_update(
        {
            "project_id": project_id,
            "seq": seq,
            "speaker": {"$in": _DISMISSABLE_SPEAKERS},
            "kind": {"$in": _DISMISSABLE_KINDS},
            "payload.state": {"$ne": "dismissed"},
        },
        {"$set": {"payload.state": "dismissed", "payload.dismissed_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    return _public(doc)


def mark_proposal_superseded(project_id: str, seq: int,
                             superseded_by: int) -> Optional[dict]:
    """Atomically move a PENDING or DECLINED slip to ``superseded`` (a Revise… /
    "Ask again" replaced it — P3 review C2: declined slips are revisable, so the
    reopened receipt's Ask-again is a real control). Returns the pre-update turn,
    or ``None`` if it was already applied/superseded (a concurrent decision won —
    the revise must abandon).

    Also settles the superseded generation's ledger row (C3): the draft was
    never applied, so its spend is ``dismissed`` with reason ``superseded`` —
    best-effort (a ledger hiccup never blocks the revise)."""
    before = claim_proposal(project_id, seq, {
        "payload.state": "superseded",
        "payload.superseded_by": superseded_by,
        "payload.decided_at": _now(),
    }, expected_states=("pending", "declined"))
    if before is not None and before.get("ledger_entry_id"):
        try:
            from app.services import ledger

            ledger.set_outcome(before["ledger_entry_id"], {
                "action": "dismissed", "reason": "superseded",
                "proposal_seq": seq,
            })
        except Exception:
            logger.warning("supersede outcome record failed (non-fatal)",
                           exc_info=True)
    return before


# action -> the terminal state a decision drives a PENDING slip to.
_DECISION_STATE = {"accept": "applied", "decline": "declined"}


def decide_proposal(project_id: str, seq: int, action: str,
                    set_extra: Optional[dict] = None) -> Optional[dict]:
    """Atomically DECIDE a pending slip (the reviews TOCTOU claim). ``action`` is
    ``accept`` (-> applied) or ``decline`` (-> declined); ``set_extra`` merges
    extra ``$set`` fields (e.g. the pre-computed ``payload.applied_span``) into the
    same atomic write. Returns the POST-update turn (review M — the endpoint
    responds with it, no trailing re-fetch), or ``None`` when the slip was already
    decided / superseded / isn't a decideable kind — the router turns that into a
    409. Accept and decline are therefore mutually exclusive: exactly one claim
    matches the pending filter, the loser gets ``None``."""
    target = _DECISION_STATE.get(action)
    if target is None:
        raise ValueError(f"unknown decision action: {action!r}")
    set_fields = {"payload.state": target, "payload.decided_at": _now()}
    if set_extra:
        set_fields.update(set_extra)
    return claim_proposal(project_id, seq, set_fields, return_after=True)


def mark_proposal_stale(project_id: str, seq: int) -> Optional[dict]:
    """Flag a still-PENDING proposal ``stale`` (its anchor no longer resolves) —
    the accept endpoint sets this before returning a 'text has moved' 409 so the
    slip renders the stale state with Re-draft/Dismiss. Conditional on pending, so
    it never stomps a decided slip."""
    return claim_proposal(project_id, seq, {"payload.stale": True})


def reopen_proposal(project_id: str, seq: int, *, stale: bool = False) -> Optional[dict]:
    """Roll an APPLIED claim back to ``pending`` — an apply raced a manuscript
    write and failed AFTER we claimed. Clears the decision stamp + any pre-set
    applied_span and (optionally) flags stale. Conditional on ``applied`` so it can
    only ever undo OUR just-made claim, never revive a genuinely-declined slip."""
    set_fields = {"payload.state": "pending"}
    if stale:
        set_fields["payload.stale"] = True
    before = _coll().find_one_and_update(
        {"project_id": project_id, "seq": seq,
         "kind": {"$in": _DECIDEABLE_KINDS}, "payload.state": "applied"},
        {"$set": set_fields,
         "$unset": {"payload.decided_at": "", "payload.applied_span": ""}},
    )
    return _public(before)


def record_proposal_result(project_id: str, seq: int, fields: dict) -> Optional[dict]:
    """Record apply results (``applied_span`` / ``appended_ids``) on an APPLIED
    slip AFTER the manuscript write landed. Conditional on ``applied`` so a
    rolled-back (reopened) slip is never re-decorated."""
    before = _coll().find_one_and_update(
        {"project_id": project_id, "seq": seq, "payload.state": "applied"},
        {"$set": {f"payload.{k}": v for k, v in fields.items()}},
        return_document=ReturnDocument.AFTER,
    )
    return _public(before)


# --- post-accept enrichment queue (P3 review E) -------------------------------
#
# Rapid accepts COALESCE: each accept pushes its {text, ref} onto the project's
# ``table_meta.post_accept_pending`` list; one ``table.post_accept`` job drains
# the whole list. Processed refs are recorded in ``post_accept_done_refs`` so a
# retry / duplicate accept never re-extracts the same source.


def queue_post_accept_item(project_id: str, text: str, ref: str) -> None:
    """Push one accepted-text item onto the project's post-accept queue."""
    _meta().update_one(
        {"_id": project_id},
        {"$push": {"post_accept_pending": {"text": text, "ref": ref}}},
        upsert=True,
    )


def drain_post_accept_items(project_id: str) -> List[dict]:
    """Atomically take EVERYTHING off the post-accept queue (find_one_and_update
    returning the PRE-image, list reset in the same op) — two concurrent drains
    can never process the same item twice. Empty list when nothing is queued."""
    before = _meta().find_one_and_update(
        {"_id": project_id},
        {"$set": {"post_accept_pending": []}},
    )
    return list((before or {}).get("post_accept_pending") or [])


def claim_post_accept_item(project_id: str, ref: str, content_hash: str) -> bool:
    """Atomically CLAIM (source_ref, content_hash) for extraction. Returns True iff
    THIS caller won the claim and should run the (billed) extraction; False if the
    exact text was already claimed/processed (skip — deduped).

    The single atomic ``$addToSet`` both checks and reserves, so the old check-then-
    act is now race-free: two concurrent jobs for the SAME text → exactly one adds
    the key (modified_count 1) and extracts, the other sees it already present
    (modified_count 0) and skips. No double bill — and WITHOUT a coarse project-wide
    lock, so DISTINCT sections still run concurrently. Keyed on the content hash, so
    an EDITED section (stable ref, new text) is a new key and re-extracts. A legacy
    pre-A4 BARE ref never blocks a composite claim (accept a one-time re-bill rather
    than permanently suppressing an edit). Release with ``unmark_post_accept_item``
    if the extraction then fails, so a retry re-claims (never a lost extraction)."""
    key = f"{ref}{content_hash}"
    res = _meta().update_one(
        {"_id": project_id},
        {"$addToSet": {"post_accept_done_refs": key}},
        upsert=True,
    )
    return res.modified_count == 1 or res.upserted_id is not None


def unmark_post_accept_item(project_id: str, ref: str, content_hash: str) -> None:
    """Release a claim (see :func:`claim_post_accept_item`) after a FAILED extraction
    so an identical re-submit re-claims and re-extracts rather than being deduped."""
    key = f"{ref}{content_hash}"
    _meta().update_one(
        {"_id": project_id},
        {"$pull": {"post_accept_done_refs": key}},
    )


def set_gate_turn_state(project_id: str, kind: str, key: str, value: str,
                        state: str) -> Optional[dict]:
    """Mirror a canon-fact / voice-anchor queue decision onto its slip: set the
    ``fact``/``anchor`` turn's ``payload.state`` (proposed -> approved|rejected).
    Matches the turn by its ``payload.<key>`` (fact_id / anchor_id). Returns the
    updated turn, or ``None`` if no such slip exists (the queue decision still
    stands — the slip echo is best-effort)."""
    after = _coll().find_one_and_update(
        {"project_id": project_id, "kind": kind, f"payload.{key}": value},
        {"$set": {"payload.state": state, "payload.decided_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    return _public(after)


def find_reply(project_id: str, speaker: str, reply_to: int) -> Optional[dict]:
    """The persona reply this leg already produced for an author turn, if any.

    Matches a stored turn by ``(project_id, speaker, payload.reply_to)`` — the
    leg-checkpoint the ``table.turn`` pipeline uses to make a retried job
    idempotent: a leg whose reply already landed is SKIPPED (no seq reserve, no
    provider call, no double bill). Callers pass ``editor``/``writer`` only, so a
    durable-failure ``system`` turn (``speaker="system"``) never counts as a
    reply — a failed leg is honestly re-run on retry.
    """
    return _public(_coll().find_one({
        "project_id": project_id,
        "speaker": speaker,
        "payload.reply_to": reply_to,
    }))


def find_riff_leg(project_id: str, root_seq: int, segment: int,
                  leg: int) -> Optional[dict]:
    """The persisted riff leg at ``(root, segment, leg)``, if any — the Phase-4
    riff checkpoint. ``find_reply`` can't checkpoint a riff leg (the same speaker
    appears twice per segment), so a riff leg is keyed by its ``(reply_to,
    segment, leg)`` triple instead. A retried job SKIPS a leg whose turn already
    landed — no seq reserve, no provider call, no double bill. A durable-failure
    ``system`` turn (kind != ``riff``) is not a leg, so a failed leg re-runs."""
    return _public(_coll().find_one({
        "project_id": project_id,
        "kind": "riff",
        "payload.reply_to": root_seq,
        "payload.segment": segment,
        "payload.leg": leg,
    }))


def find_riff_pitches(project_id: str, root_seq: int, segment: int) -> List[dict]:
    """The persisted pitch slips for a riff segment, ascending by seq. Non-empty
    means the pitches leg already ran — the retry checkpoint skips it (one call,
    one ledger row, never re-billed)."""
    return [
        _public(d) for d in _coll().find({
            "project_id": project_id,
            "kind": "riff_pitch",
            "payload.reply_to": root_seq,
            "payload.segment": segment,
        }).sort("seq", 1)
    ]


def _env_coll():
    return db.db[RIFF_ENV_COLLECTION]


def get_riff_pitches_envelope(project_id: str, root_seq: int,
                              segment: int) -> Optional[dict]:
    """The persisted pitch-set envelope for a riff segment, or ``None`` (Group A).

    The pitches leg persists the WHOLE validated set atomically as one envelope
    BEFORE fanning it out into individual ``riff_pitch`` turns. This envelope is
    the retry checkpoint: present → the billed distill call already ran (skip it),
    fan-out heals any missing rows; absent → make the call. It lives in its OWN
    collection so it is never rendered and never enters a prompt tail."""
    return _env_coll().find_one({
        "project_id": project_id, "root_seq": root_seq, "segment": segment})


def save_riff_pitches_envelope(project_id: str, root_seq: int, segment: int,
                               pitches: List[dict],
                               ledger_entry_id: Optional[str]) -> dict:
    """Persist the validated pitch set ONCE (insert-or-get). The unique
    ``(project_id, root_seq, segment)`` index makes this atomic: a racing second
    writer (or a retry) gets ``DuplicateKeyError`` and reads the existing envelope
    back, so the billed distill result is durable before any fan-out and is never
    re-billed."""
    existing = get_riff_pitches_envelope(project_id, root_seq, segment)
    if existing is not None:
        return existing
    doc = {
        "_id": uuid4().hex,
        "project_id": project_id,
        "root_seq": root_seq,
        "segment": segment,
        "pitches": [dict(p) for p in pitches],
        "ledger_entry_id": ledger_entry_id,
        "created_at": _now(),
    }
    try:
        _env_coll().insert_one(doc)
        return doc
    except DuplicateKeyError:
        return get_riff_pitches_envelope(project_id, root_seq, segment) or doc


def find_riff_pitch_at(project_id: str, root_seq: int, segment: int,
                       pitch_index: int) -> Optional[dict]:
    """The persisted pitch at ``(root, segment, pitch_index)``, if any — the
    per-index fan-out checkpoint (mirrors :func:`find_riff_leg`). A retry re-runs
    ONLY the un-persisted indices, never re-billing (the whole set shares one
    ledger row via the envelope)."""
    return _public(_coll().find_one({
        "project_id": project_id,
        "kind": "riff_pitch",
        "payload.reply_to": root_seq,
        "payload.segment": segment,
        "payload.pitch_index": pitch_index,
    }))


def claim_pitch(project_id: str, seq: int, target_state: str, *,
                expected=("pending",), set_extra: Optional[dict] = None) -> Optional[dict]:
    """Atomically claim a ``riff_pitch`` slip: conditionally move it to
    ``target_state`` IFF its ``payload.state`` is one of ``expected`` (the TOCTOU
    claim — exactly one concurrent decision wins; the loser gets ``None`` → 409).
    Returns the POST-update turn (the endpoint responds with it)."""
    set_fields = {"payload.state": target_state, "payload.decided_at": _now()}
    if set_extra:
        set_fields.update(set_extra)
    doc = _coll().find_one_and_update(
        {"project_id": project_id, "seq": seq, "kind": "riff_pitch",
         "payload.state": {"$in": list(expected)}},
        {"$set": set_fields},
        return_document=ReturnDocument.AFTER,
    )
    return _public(doc)


def supersede_pending_pitches(project_id: str, root_seq: int,
                              segment: int) -> List[dict]:
    """Atomically move every still-PENDING pitch of a segment to ``superseded``
    (a steer replaced them). Each pitch is claimed independently (pending-only),
    so a concurrent take/decline on one pitch is never stomped. Returns the
    superseded (after-image) turns."""
    pending = list(_coll().find({
        "project_id": project_id, "kind": "riff_pitch",
        "payload.reply_to": root_seq, "payload.segment": segment,
        "payload.state": "pending",
    }))
    out: List[dict] = []
    for d in pending:
        got = claim_pitch(project_id, d["seq"], "superseded", expected=("pending",))
        if got is not None:
            out.append(got)
    return out


def last_riff_segment(project_id: str, root_seq: int) -> int:
    """The highest segment number seen among a riff root's persisted riff/pitch
    turns (1 if none) — a steer continues at ``last + 1`` with a full budget."""
    for d in _coll().find(
        {"project_id": project_id, "kind": {"$in": ["riff", "riff_pitch"]},
         "payload.reply_to": root_seq},
        {"payload.segment": 1},
    ).sort("payload.segment", -1).limit(1):
        return int((d.get("payload") or {}).get("segment") or 1)
    return 1


def set_turn_request(project_id: str, seq: int, request: dict) -> Optional[dict]:
    """Attach a structured ``request`` to an existing author turn (the steer's
    idle path turns its steer turn into the continuation-segment trigger)."""
    return _public(_coll().find_one_and_update(
        {"project_id": project_id, "seq": seq, "speaker": "author"},
        {"$set": {"payload.request": dict(request)}},
        return_document=ReturnDocument.AFTER,
    ))


def record_pitch_proposal_seq(project_id: str, pitch_seq: int,
                              proposal_seq: int) -> Optional[dict]:
    """Back-link the proposal a Take generated onto its pitch (the receipt's
    'view proposal →' jump). Best-effort; matches the pitch by seq + kind."""
    return _public(_coll().find_one_and_update(
        {"project_id": project_id, "seq": pitch_seq, "kind": "riff_pitch"},
        {"$set": {"payload.proposal_seq": proposal_seq}},
        return_document=ReturnDocument.AFTER,
    ))


def settle_pitch_ledger_outcome(project_id: str, root_seq: int,
                                segment: int) -> Optional[str]:
    """Apply the sticky shared-row outcome (Binding 4). All pitches of a segment
    come from ONE provider call → ONE ledger row (they share ``ledger_entry_id``),
    so per-pitch outcomes can't each own it. The row becomes ``accepted`` the
    moment ANY pitch is taken and STAYS accepted (a later decline/supersede never
    downgrades it — recomputing from current states is naturally sticky); it
    becomes ``dismissed`` only when the LAST undecided pitch resolves with no
    take. While any pitch is still pending, nothing is recorded. Idempotent — safe
    to call after every pitch decision. Returns the outcome action recorded, if
    any (best-effort: a ledger hiccup never blocks the decision)."""
    pitches = find_riff_pitches(project_id, root_seq, segment)
    if not pitches:
        return None
    entry_id = next((p.get("ledger_entry_id") for p in pitches
                     if p.get("ledger_entry_id")), None)
    if not entry_id:
        return None
    states = [(p.get("payload") or {}).get("state") for p in pitches]
    action: Optional[str] = None
    if "taken" in states:
        action = "accepted"
    elif all(s in ("declined", "superseded") for s in states):
        action = "dismissed"
    if action is None:
        return None
    try:
        from app.services import ledger

        # LAST-WRITE-WINS (D3): the shared pitch row is settled from the pitches'
        # CURRENT states every call, so replace (not append) — a transient/racing
        # settle can never permanently poison it.
        ledger.replace_outcome(entry_id, {"action": action, "reply_to": root_seq})
    except Exception:
        logger.warning("pitch ledger outcome record failed (non-fatal)",
                       exc_info=True)
    return action


def get_turn(project_id: str, seq: int) -> Optional[dict]:
    """The single turn at ``(project_id, seq)`` (or ``None``) — a direct find_one,
    never a scan of :func:`list_turns`. Used by the /reply endpoint (resolve the
    author turn to reply against) and the pipeline (the author turn's quotes)."""
    return _public(_coll().find_one({"project_id": project_id, "seq": seq}))


def list_turns(project_id: str, after_seq: int = 0, limit: int = DEFAULT_LIST_LIMIT) -> List[dict]:
    """Desk turns for a project in ASCENDING seq order, only those with
    ``seq > after_seq`` (the rehydration cursor), capped at ``limit``. Returns an
    empty list for a project with no turns (never an error)."""
    cursor = (
        _coll()
        .find({"project_id": project_id, "seq": {"$gt": after_seq}})
        .sort("seq", 1)
        .limit(limit)
    )
    return [_public(d) for d in cursor]


def list_turns_tail(project_id: str, limit: int = 40) -> List[dict]:
    """The NEWEST ``limit`` turns for a project, returned in ASCENDING seq order.

    A bounded tail read for prompt assembly: sort seq DESC + limit (so the DB
    hands back only the recent window, never the oldest-N head that
    :func:`list_turns` would), then reverse to ascending so the caller renders
    oldest→newest. Empty list for a project with no turns."""
    cursor = (
        _coll()
        .find({"project_id": project_id})
        .sort("seq", -1)
        .limit(limit)
    )
    docs = [_public(d) for d in cursor]
    docs.reverse()
    return docs


def clear_turns(project_id: str) -> int:
    """HARD-delete the whole table conversation for a project (GW3.6 slice 3).

    Removes every ``table_turns`` doc for the project (so :func:`list_turns` /
    :func:`list_turns_tail` return empty and the next Editor/Writer turn starts
    with no prior-thread history) plus the project's riff-pitch envelopes (the
    only other per-conversation ephemeral store). BOTH deletes are scoped to
    ``project_id`` — never a broad match — so no other project is touched. The
    per-project seq counter (``table_meta``) is left alone: seqs stay monotonic,
    which is harmless once the turns are gone and avoids any reuse race.

    Destructive by design: the requirement is a hard clear (user decision
    2026-07-25); the ledger retains every AI call's prompt/output as the audit
    trail, so nothing needed for recovery is lost. Idempotent — clearing an
    already-empty thread returns 0. Returns the count of turns deleted."""
    _env_coll().delete_many({"project_id": project_id})
    result = _coll().delete_many({"project_id": project_id})
    return int(result.deleted_count)
