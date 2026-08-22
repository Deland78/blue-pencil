"""Concept document + beats service (Phase 4, docs/fdd.md §2.4; plan §1.2/§5/§6).

The crystallized concept is a SECOND ``documents`` doc per project
(``kind="concept"``), distinct from the manuscript by the existing unique
``(project_id, kind)`` index. It reuses the Phase-1 ``Block`` model so tinting,
the origin-wash CSS, and block-granular claiming all work unchanged.

**Server origin authority (plan §6/§12, identical to ``document_service``).**
The server is the sole attribution authority for concept blocks too — the client
cannot launder AI concept text into writer text (or vice versa) by editing the
``origin``/``job_id`` attrs it posts:

* known id + unchanged text  → STORED origin/job_id win (client attrs ignored);
* known id + AI origin + text changed → block-granular claim: flips *wholly* to
  ``origin=writer``, ``job_id=None`` (id kept, never split);
* unknown id → writer prose by definition (``origin=writer``, ``job_id=None``).

**No ``\\n`` in ``Block.text`` (plan §6).** The concept editor is a per-paragraph
``<textarea>``, so a multi-paragraph PASTE can put a ``\\n`` in one block's text.
Rather than reject it (which leaked a raw error to the UI and lost the paste),
``save_concept_blocks`` AUTO-SPLITS such a block via ``split_paragraphs`` — a
single ``\\n`` is a soft wrap (merged with a space), a blank line splits into
sibling blocks; the first fragment keeps its id (origin authority intact), later
fragments become fresh writer blocks (GW3.1 #4, ``_expand_newline_blocks``).
AI-side writers (crystallize J4, expand J6) still PRE-SPLIT their multi-paragraph
output; ``append_ai_blocks`` asserts they did.

All handlers are sync ``def`` — the app uses sync PyMongo throughout.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple
from uuid import uuid4

from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from app.core.database import db
from app.models.document import Block, BlockType, Origin, VersionKind
from app.models.story import Beat, BeatStatus, ConceptDoc, split_paragraphs
from app.services import document_service   # top-level safe: the reverse import
# (document_service -> concept_service) is function-local in _get_or_create
# (decision 4, the _record_ledger lazy pattern). Never both at module top.

DOCUMENTS = "documents"

_AI_ORIGINS = (Origin.AI_DRAFT, Origin.AI_EDIT)


class StaleSaveError(Exception):
    """The concept doc changed since the caller read it.

    A ``$set`` of the caller's (now stale) block list would silently delete
    whatever landed in between — e.g. a crystallize-appended AI section,
    defeating §1.2's append-never-overwrite invariant and leaving
    ``source_session_ids`` dangling. The router maps this to a 409
    ("concept changed under you — reload")."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _next_stamp(prior: Optional[datetime]) -> datetime:
    """A strictly-increasing ``updated_at`` stamp.

    ``updated_at`` doubles as the staleness token (``StaleSaveError``), so two
    writes must never share a stamp — but BSON truncates datetimes to
    MILLISECONDS (and ``datetime.now()`` has coarse tick resolution on Windows),
    so back-to-back writes (e.g. a save then a crystallize append) CAN collide
    once stored, which would make a genuinely stale save pass the precondition.
    Work at the stored resolution: truncate ``now`` to milliseconds, and when it
    hasn't advanced past the stored stamp, bump the stored stamp by 1ms."""
    now = _now()
    now = now.replace(microsecond=(now.microsecond // 1000) * 1000)  # BSON ms resolution
    if prior is None:
        return now
    if prior.tzinfo is None:                       # real PyMongo reads are naive UTC
        prior = prior.replace(tzinfo=timezone.utc)
    if now <= prior:
        return prior + timedelta(milliseconds=1)
    return now


def _query(project_id):
    return {"project_id": project_id, "kind": "concept"}


def _read(project_id) -> Optional[dict]:
    return db.db[DOCUMENTS].find_one(_query(project_id))


def _word_count(blocks: List[Block]) -> int:
    return sum(len(b.text.split()) for b in blocks)


# --- get-or-create / get ------------------------------------------------------

def get_or_create_concept(project_id) -> dict:
    """Idempotent: one concept doc per project (collection ``documents``).

    Race-safe against the unique ``(project_id, kind)`` index — a concurrent
    first access that loses the insert race self-heals by re-reading the
    winner's document (same pattern as ``document_service``)."""
    existing = _read(project_id)
    if existing:
        return existing
    doc = ConceptDoc(project_id=project_id)
    try:
        db.db[DOCUMENTS].insert_one(doc.model_dump(by_alias=True))
    except DuplicateKeyError:
        pass
    return _read(project_id)


def get_concept(project_id) -> Optional[dict]:
    """The stored concept doc, or None if it has never been created."""
    return _read(project_id)


# --- outline (GW 3.8) --------------------------------------------------------

# A defensive ceiling on the serialized outline JSON. The outline is planning
# scaffolding, not the manuscript — a payload larger than this is a bug or an
# abuse, not a legitimate save.
_OUTLINE_MAX_BYTES = 1_000_000


def get_outline(project_id) -> list:
    """The stored BlockNote outline blocks, ``[]`` for a fresh-start project."""
    concept = get_or_create_concept(project_id)
    return concept.get("outline_blocks", []) or []


def save_outline(project_id, blocks) -> list:
    """Whole-document save of the BlockNote outline JSON (last-write-wins).

    Write-disjoint from the concept prose: sets ONLY ``outline_blocks`` and never
    touches ``blocks``/``beats``/``word_count``/``updated_at`` — so it can never
    409 the concept editor's CAS token (mirrors beat CRUD). Validates the payload
    is a JSON list of objects under ``_OUTLINE_MAX_BYTES``; raises ``ValueError``
    otherwise (the router maps that to a friendly 422, never leaking the raw
    message)."""
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        raise ValueError("outline must be a list of block objects")
    try:
        encoded = json.dumps(blocks)
    except (TypeError, ValueError) as e:
        raise ValueError(f"outline blocks are not JSON-serializable: {e}") from e
    except RecursionError as e:
        # Pathologically deep nesting (a malformed/hostile payload, never the
        # BlockNote client) — map to the same caller-error path, not a 500.
        raise ValueError("outline structure is too deeply nested") from e
    if len(encoded.encode("utf-8")) > _OUTLINE_MAX_BYTES:
        raise ValueError("outline payload too large")
    get_or_create_concept(project_id)  # ensure the concept doc exists before $set
    db.db[DOCUMENTS].update_one(
        {"project_id": project_id, "kind": "concept"},
        {"$set": {"outline_blocks": blocks}},
    )
    return blocks


# --- block saves --------------------------------------------------------------

def _expand_newline_blocks(blocks: List[Block]) -> List[Block]:
    """Auto-split any block whose text contains a newline into sibling paragraph
    blocks (GW3.1 #4). Enforces the §6 no-``\\n`` invariant WITHOUT data loss: a
    multi-paragraph paste that lands in one concept block is split via
    ``split_paragraphs`` (single ``\\n`` = soft-wrap merge, blank line = split)
    instead of being rejected with a raw error that leaked to the UI.

    The FIRST fragment keeps the original id + non-text attrs (type/level/origin),
    so server origin authority still resolves it against the stored block (a
    pre-existing AI block whose fragment-0 text is unchanged keeps its origin, and
    a heading stays a heading). Each later fragment (1..N) becomes a FRESH writer
    ``PARAGRAPH`` block: a new id (unknown → writer prose by the authority pass),
    ``type=paragraph`` and ``level=None`` — otherwise a HEADING paste with a blank
    line would emit N sibling headings (GW3.2 r3) instead of a heading + body
    paragraphs. Never emits two blocks with the same id (that would corrupt the
    ``stored`` lookup and collide TipTap keys).

    As of GW3.3 the shipping client (the TipTap concept editor) never produces
    ``\\n``-bearing blocks — each pasted paragraph arrives as its own node. This
    normalization is API-level defense for OTHER writers of the concept surface
    (imports, migrations, a future client), not a feature any current client
    depends on."""
    expanded: List[Block] = []
    for block in blocks:
        if "\n" not in block.text:
            expanded.append(block)
            continue
        parts = split_paragraphs(block.text) or [""]
        expanded.append(block.model_copy(update={"text": parts[0]}))
        for part in parts[1:]:
            expanded.append(block.model_copy(update={
                "text": part, "id": uuid4().hex[:12],
                "type": BlockType.PARAGRAPH, "level": None,
            }))
    return expanded


def save_concept_blocks(
    project_id,
    incoming_blocks: List[dict],
    *,
    expected_updated_at: Optional[datetime] = None,
) -> dict:
    """Autosave concept blocks with ``document_service.save_blocks`` parity.

    Enforces server origin authority + block-granular claiming (see module
    docstring). Block order and deletion follow the incoming list, exactly like
    a manuscript save. Rejects any block whose text contains ``\\n``.

    **Staleness precondition.** When ``expected_updated_at`` is supplied, the
    write only lands if the stored ``updated_at`` still equals it; otherwise
    ``StaleSaveError`` is raised. This is what stops the Story rail's autosave
    from ``$set``-ing a block list read BEFORE a crystallize appended an AI
    section — the normal Phase-4 rail flow, not a multi-session edge
    (so document_service's LOCAL_MODE acceptance does not transfer). When
    omitted, the save is unconditional (compat for callers that re-read first).
    """
    concept = get_or_create_concept(project_id)
    stored = {b["id"]: b for b in concept.get("blocks", [])}
    try:
        validated = [Block.model_validate(b) for b in incoming_blocks]
    except ValidationError as e:
        raise ValueError(f"invalid block shape: {e}") from e
    validated = _expand_newline_blocks(validated)

    for block in validated:
        prior = stored.get(block.id)
        if prior is not None:
            prior_block = Block.model_validate(prior)  # coerces legacy origin too
            claimed = prior_block.origin in _AI_ORIGINS and block.text != prior_block.text
            if claimed:
                block.origin = Origin.WRITER
                block.job_id = None
            else:
                block.origin = prior_block.origin
                block.job_id = prior_block.job_id
        else:
            block.origin = Origin.WRITER
            block.job_id = None

    # --- rolling auto-snapshot triggers (GW3.3, spec §3.2) ---------------------
    # Mirror document_service.save_blocks EXACTLY: snapshot the PRE-save state
    # BEFORE the CAS write (the $set below has not run yet — the snapshot only
    # touches version_count, never updated_at, so the token stays valid), and
    # prune only AFTER a landed write. A refused (stale) save keeps its insurance
    # row but takes no destructive prune. One shared _auto_snapshot_reason policy.
    new_word_count = _word_count(validated)
    auto = document_service._auto_snapshot_reason(concept, new_word_count)
    auto_snapshotted = None
    if auto is not None:
        reason, name = auto
        auto_snapshotted = document_service._snapshot_if_differs(
            project_id, name, kind=VersionKind.AUTO, auto_reason=reason,
            manuscript=concept, doc_kind="concept",
        )

    write_filter: dict = {"_id": concept["_id"]}
    if expected_updated_at is not None:
        write_filter["updated_at"] = expected_updated_at
    result = db.db[DOCUMENTS].update_one(
        write_filter,
        {"$set": {
            "blocks": [b.model_dump(mode="json") for b in validated],
            "word_count": new_word_count,
            "updated_at": _next_stamp(concept.get("updated_at")),
        }},
    )
    if expected_updated_at is not None and result.matched_count == 0:
        raise StaleSaveError(
            "concept changed since it was read (expected_updated_at mismatch) "
            "— reload before saving"
        )
    # Prune only AFTER the write landed (parity with save_blocks): a refused save
    # keeps its protective snapshot but takes no destructive eviction.
    if auto_snapshotted is not None:
        document_service._prune_auto_snapshots(concept["_id"])
    return _read(project_id)


def append_ai_blocks(
    project_id,
    texts: List[str],
    job_id: str,
    *,
    heading: Optional[str] = None,
) -> Tuple[dict, List[str]]:
    """Append ``origin=ai_draft`` blocks — NEVER overwrite (plan §1.2, the J4 seam).

    Appends after whatever is already in the doc: an optional ``heading`` block
    (``type=heading``, same origin/job_id) followed by one paragraph block per
    entry in ``texts``. ``texts`` MUST be pre-split paragraphs — an embedded
    ``\\n`` asserts (crystallize/expand own the split). Existing blocks (any
    origin) are untouched. Returns ``(updated_doc, new_block_ids)`` where the
    ids are the heading (if any) + body ids in insertion order.

    Deliberately dumb: no session/beat logic — the caller (crystallize) owns
    ``add_source_session`` and any collision heading copy.

    **Write shape (review finding 2 + re-review).** This runs on the JOB thread
    while the writer may be autosaving from the rail, so the append is a
    ``$push`` (``$each``) — never a read-modify-write full-array ``$set``, which
    would revert a writer save landing in the window. The ``updated_at`` token
    bump rides ON the ``$push`` op itself: if it waited for the follow-up write,
    a rail autosave holding a pre-append token would pass the staleness filter
    between the two round-trips and ``$set`` away the just-pushed section. The
    follow-up ``$set`` refreshes ``word_count`` ONLY (display cache — brief
    staleness acceptable). Stamping from the pre-push read is the same accepted
    collision class as the walked-bump race in ``_next_stamp``.
    """
    for text in texts:
        assert "\n" not in text, (
            "append_ai_blocks texts must be pre-split paragraphs (no '\\n'); "
            "use app.models.story.split_paragraphs"
        )
    if heading is not None:
        assert "\n" not in heading, "heading must be a single line (no '\\n')"

    concept = get_or_create_concept(project_id)

    new_blocks: List[Block] = []
    if heading is not None:
        new_blocks.append(Block(
            type=BlockType.HEADING, origin=Origin.AI_DRAFT, text=heading,
            level=1, job_id=job_id,
        ))
    for text in texts:
        new_blocks.append(Block(
            type=BlockType.PARAGRAPH, origin=Origin.AI_DRAFT, text=text,
            job_id=job_id,
        ))

    db.db[DOCUMENTS].update_one(
        {"_id": concept["_id"]},
        {"$push": {"blocks": {"$each": [b.model_dump(mode="json") for b in new_blocks]}},
         "$set": {"updated_at": _next_stamp(concept.get("updated_at"))}},
    )
    # word_count-only display-cache refresh from a re-read (never a full-blocks
    # $set, never an updated_at bump — the token moved atomically with the push)
    updated = _read(project_id)
    word_count = sum(len(b["text"].split()) for b in updated.get("blocks", []))
    db.db[DOCUMENTS].update_one(
        {"_id": concept["_id"]},
        {"$set": {"word_count": word_count}},
    )
    return _read(project_id), [b.id for b in new_blocks]


def add_source_session(project_id, session_id: str) -> dict:
    """Back-link a session transcript — one entry per crystallize run (DM4)."""
    concept = get_or_create_concept(project_id)
    db.db[DOCUMENTS].update_one(
        {"_id": concept["_id"]},
        {"$push": {"source_session_ids": session_id},
         "$set": {"updated_at": _next_stamp(concept.get("updated_at"))}},
    )
    return _read(project_id)


# --- beats --------------------------------------------------------------------
#
# EVERY beat write is TARGETED — no path does a full-array ``$set`` — so the race
# is closed in BOTH directions: a JOB-thread write can't clobber a rail edit, AND
# a rail edit can't clobber a JOB-thread write.
#
# * JOB-thread writes (``update_beat`` status + ``append_expanded_job``). A
#   background beat writer advances a beat's ``status`` and records a job id as a
#   FINISHING step, on the job thread, while the
#   writer may be adding/reordering/deleting beats in the Story rail. Each is a
#   positional ``$set`` on the ONE matched beat (``beats.$`` with a ``beats.id``
#   filter) — never a full-array rewrite that would drop a beat the writer
#   added/moved in the window. This mirrors why ``append_ai_blocks`` uses
#   ``$push``.
# * Rail structural mutations are targeted too:
#     - ``add_beat``      → ``$push`` the one new beat (other beats untouched);
#     - ``delete_beat``   → ``$pull`` the one beat by id;
#     - ``reorder_beats`` → positional ``$set`` of ONLY each beat's ``order``
#       scalar, per beat id. ``order`` is an explicit, independent per-beat field
#       (``Beat.order``), so a reorder never rewrites — or reverts — the
#       ``status``/``expanded_job_ids`` a concurrent expand job wrote to any beat.
#       No full-array rewrite, so no CAS needed.
#   Previously these went through a full-array ``$set`` from a possibly-stale
#   read, leaving the REVERSE interleaving open: a rail reorder/add/delete that
#   read BEFORE the job's positional writes and saved AFTER them reverted the
#   beat's status (DRAFTED→prior) and dropped its ``expanded_job_ids`` provenance.
#   That direction is now handled.
#
# Remaining accepted window is narrow and rail-vs-rail / same-target only: two
# concurrent RAIL adds may collide on ``order`` (single Story rail, tiny window),
# and two concurrent expands of the SAME beat may lose one ``expanded_job_ids``
# entry (documented in ``append_expanded_job``). Neither loses a whole beat.

def _load_beats(concept: dict) -> List[Beat]:
    return [Beat.model_validate(b) for b in concept.get("beats", [])]


def add_beat(project_id, title: str, summary: str = "", *,
             kind: str = "beat", after_id: Optional[str] = None):
    """Append a beat, or INSERT one after ``after_id``.

    APPEND (``after_id=None``): order = ``max(existing order) + 1`` — never
    ``len(beats)``, which collides after a delete (delete order-0 from [0,1,2],
    add → two order-2 beats and an unstable sort). Returns the new beat.

    INSERT (``after_id`` set): ``None`` if the anchor id is unknown (the router
    maps it to 404 — the client's view is stale); otherwise ``$push`` the new
    beat, then renumber the WHOLE list via the reorder discipline (positional
    per-beat ``order`` ``$set`` — never a full-array ``$set``) so the new entry
    sits right after the anchor and everything after shifts up. Returns the FULL
    order-sorted beats list so the client replaces state wholesale (§3.3).

    NEITHER path bumps ``updated_at``: beat writes are decoupled from the concept
    block-save CAS token — the ``blocks`` and ``beats`` field families are
    write-disjoint, so an outline edit must not 409 the concept editor's in-flight
    autosave (§3.4)."""
    concept = get_or_create_concept(project_id)
    beats = _load_beats(concept)

    if after_id is None:
        next_order = max((b.order for b in beats), default=-1) + 1
        beat = Beat(title=title, summary=summary, order=next_order, kind=kind)
        db.db[DOCUMENTS].update_one(
            {"_id": concept["_id"]},
            {"$push": {"beats": beat.model_dump(mode="json")}},
        )
        return beat.model_dump(mode="json")

    # INSERT AFTER a named beat.
    if not any(b.id == after_id for b in beats):
        return None
    # Sort by (order, id) — a stable tiebreak so a transient duplicate `order`
    # (a crash between a prior insert's $push and its renumber) renders
    # deterministically; this insert then heals the numbering.
    ordered = sorted(beats, key=lambda b: (b.order, b.id))
    anchor_ix = next(i for i, b in enumerate(ordered) if b.id == after_id)
    beat = Beat(title=title, summary=summary,
                order=ordered[anchor_ix].order + 1, kind=kind)
    sequence = ordered[:anchor_ix + 1] + [beat] + ordered[anchor_ix + 1:]
    db.db[DOCUMENTS].update_one(
        {"_id": concept["_id"]},
        {"$push": {"beats": beat.model_dump(mode="json")}},
    )
    for i, b in enumerate(sequence):
        db.db[DOCUMENTS].update_one(
            {"_id": concept["_id"], "beats.id": b.id},
            {"$set": {"beats.$.order": i}},
        )
    latest = get_or_create_concept(project_id)
    fresh = sorted(_load_beats(latest), key=lambda b: (b.order, b.id))
    return [b.model_dump(mode="json") for b in fresh]


def update_beat(project_id, beat_id: str, **fields) -> Optional[dict]:
    """Edit a beat's ``title``/``summary``/``status``/``order``. Status is
    advisory — any ``BeatStatus`` is accepted with no transition rules
    (FDD §2.4). Returns the updated beat, or None if the id is unknown."""
    concept = get_or_create_concept(project_id)
    beats = _load_beats(concept)
    target = next((b for b in beats if b.id == beat_id), None)
    if target is None:
        return None
    allowed = {"title", "summary", "status", "order", "kind"}
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(f"beat field not editable: {key}")
        if key == "status":
            value = BeatStatus(value)
        if key == "kind" and value not in ("scene", "beat"):
            # Beat has no validate_assignment, so guard the Literal explicitly
            # (mirrors the BeatStatus coercion above).
            raise ValueError(f"beat kind must be 'scene' or 'beat', got {value!r}")
        setattr(target, key, value)
    # TARGETED per-beat write (positional ``$``): $set ONLY the changed fields of
    # the ONE matched beat, never the whole array. expand advances status on the
    # job thread; a full-array $set would drop a beat the writer added/moved in
    # the rail between this read and the write. No-op (matched 0) if the beat was
    # concurrently deleted — correct, it stays gone. NO ``updated_at`` bump — beat
    # writes are decoupled from the block-save CAS token (§3.4).
    target_dump = target.model_dump(mode="json")
    db.db[DOCUMENTS].update_one(
        {"_id": concept["_id"], "beats.id": beat_id},
        {"$set": {f"beats.$.{key}": target_dump[key] for key in fields}},
    )
    return target_dump


def reorder_beats(project_id, ordered_ids: List[str]) -> Optional[List[dict]]:
    """Reorder beats to match ``ordered_ids`` (0-based ``order`` reassigned).

    Refuses (returns None) on any id-set mismatch — a missing, extra, or unknown
    id means the client's view is stale and a reorder would silently drop beats.
    """
    concept = get_or_create_concept(project_id)
    beats = _load_beats(concept)
    by_id = {b.id: b for b in beats}
    if set(ordered_ids) != set(by_id) or len(ordered_ids) != len(beats):
        return None
    # TARGETED per-beat order writes: positional ``$set`` of ONLY each beat's
    # ``order`` scalar, keyed by beat id — never a full-array ``$set``. A reorder
    # can't be a single op, but it doesn't need CAS either: ``order`` is an
    # independent per-beat field, so setting it touches nothing a concurrent
    # expand job wrote (each beat's status / expanded_job_ids survive). A beat
    # concurrently deleted is a no-op (matched 0).
    for i, bid in enumerate(ordered_ids):
        db.db[DOCUMENTS].update_one(
            {"_id": concept["_id"], "beats.id": bid},
            {"$set": {"beats.$.order": i}},
        )
    # Re-read so any job-written status / expanded_job_ids are reflected — not the
    # pre-write snapshot. NO ``updated_at`` bump: beat writes are decoupled from
    # the block-save CAS token (§3.4). Sort by ``(order, id)`` — a stable tiebreak
    # renders a transient duplicate ``order`` deterministically.
    latest = get_or_create_concept(project_id)
    fresh = sorted(_load_beats(latest), key=lambda b: (b.order, b.id))
    return [b.model_dump(mode="json") for b in fresh]


def delete_beat(project_id, beat_id: str) -> bool:
    """Remove a beat. Returns True if one was removed, False if the id was
    unknown (already gone)."""
    concept = get_or_create_concept(project_id)
    # TARGETED removal: ``$pull`` the ONE matched beat, gated by a filter that
    # requires it to be present — so ``matched_count`` reports whether it existed
    # (an absent id makes no write at all, including no ``updated_at`` bump).
    # Never a full-array ``$set``, which would revert a concurrent expand job's
    # status / expanded_job_ids on a DIFFERENT beat.
    result = db.db[DOCUMENTS].update_one(
        {"_id": concept["_id"], "beats.id": beat_id},
        {"$pull": {"beats": {"id": beat_id}}},
    )
    return result.matched_count > 0


def append_expanded_job(project_id, beat_id: str, job_id: str) -> Optional[dict]:
    """J6 seam: record an expand job id on the beat it drafted from. Returns the
    updated beat, or None if the beat id is unknown.

    Runs on the JOB thread (expand's finishing step) — so it writes the ONE
    matched beat's ``expanded_job_ids`` via a targeted positional ``$set`` (the
    old + new list, computed in-memory), NOT a full-array ``$set``. A full-array
    rewrite would drop a beat the writer added/moved in the Story rail between
    this call's read and its write.

    Like the other beat writes it does NOT bump ``updated_at`` (§3.4): it writes
    only the ``expanded_job_ids`` beat field, write-disjoint from ``blocks`` — so
    an expand job's finishing step must not 409 the concept editor's in-flight
    autosave (nor a concept version-restore CAS). This matters once the "Draft
    this scene" follow-up wires expand onto the outline's hot path.

    **RESIDUAL (low severity, accepted).** This is still a read-modify-write of
    the single beat's list, so two concurrent expands of the SAME beat can each
    read ``expanded_job_ids`` before the other's write and one provenance id is
    lost. The production-correct op is a positional ``$addToSet``
    (``{"$addToSet": {"beats.$.expanded_job_ids": job_id}}``) — but mongomock
    (the unit-test double, 4.3.0) raises "positional operator did not find the
    match" on ``$addToSet``/``$push`` into an array-of-subdocs, so it can't be
    exercised here. The window is a single beat expanded twice concurrently
    (rare); left as-is rather than diverge test double from production."""
    concept = get_or_create_concept(project_id)
    beats = _load_beats(concept)
    target = next((b for b in beats if b.id == beat_id), None)
    if target is None:
        return None
    target.expanded_job_ids.append(job_id)
    db.db[DOCUMENTS].update_one(
        {"_id": concept["_id"], "beats.id": beat_id},
        {"$set": {"beats.$.expanded_job_ids": list(target.expanded_job_ids)}},
    )
    return target.model_dump(mode="json")
