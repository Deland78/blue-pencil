"""Manuscript document service (Phase 1, docs/fdd.md §2.2/§2.7/§6).

Single read/write path for a project's manuscript and its version history.
All handlers are sync ``def`` — the app uses sync PyMongo throughout.

Invariant: **history only grows.** Restoring an older version creates a new
version whose blocks are the old version's; it never edits the past.
"""
from __future__ import annotations

import difflib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from uuid import uuid4

from bson import ObjectId
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from app.core.database import db
from app.models.story_types import StoryType
from app.services.time_utils import age_exceeds
from app.models.document import (
    Block,
    BlockType,
    DocVersion,
    ManuscriptDoc,
    Origin,
    VersionKind,
)

logger = logging.getLogger(__name__)

DOCUMENTS = "documents"
VERSIONS = "doc_versions"

# --- per-story .gwstory export/import (GW 3.7 PR2, spec §6) -------------------
GWSTORY_FORMAT = "gwstory"
GWSTORY_FORMAT_VERSION = 1
# Guardrails against a malformed/hostile import file — well above any real
# manuscript (spec §6.4). Enforced BEFORE any write; a violation is a 422.
MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_BLOCKS = 20_000


class ImportValidationError(ValueError):
    """A ``.gwstory`` import payload failed validation (bad format/version/size/
    block shape). The router maps it to 422 with the human-readable message; the
    import performs **no partial write** when this is raised."""

_AI_ORIGINS = (Origin.AI_DRAFT, Origin.AI_EDIT)

# Rolling auto-snapshot policy (GW3 P0, UAT U2 data-safety).
# Large-deletion guard: snapshot the pre-save state when a save drops at least
# max(LARGE_DELETION_MIN_WORDS, LARGE_DELETION_FRACTION * stored word count).
LARGE_DELETION_MIN_WORDS = 50
LARGE_DELETION_FRACTION = 0.10
# Rolling cadence: on autosave, checkpoint the pre-save state once the newest
# version is older than this. Retention is per-reason (review fix E): routine
# cadence checkpoints and disaster (deletion-guard / revert-insurance) snapshots
# are separate pools, so ~3 hours of ordinary writing can never evict the one
# snapshot taken right before a catastrophic deletion.
AUTO_SNAPSHOT_INTERVAL_MINUTES = 10
AUTO_SNAPSHOT_KEEP = 20            # `auto_reason: "cadence"` pool (+ legacy rows)
AUTO_DELETION_GUARD_KEEP = 10      # `auto_reason: "deletion_guard"` pool
AUTO_REPLACE_ALL_KEEP = 10         # `auto_reason: "replace_all"` pool (find & replace)


class StaleFixError(Exception):
    """A fix's anchor no longer matches the block text — the block moved on."""


class StaleSaveError(Exception):
    """The manuscript changed since the caller read it (Phase 4 J8, §12).

    A ``$set`` of the caller's (now stale) block list would silently delete
    whatever landed in between — most concretely an expand/crystallize job's
    just-``$push``-ed ``ai_draft`` blocks. Same contract as
    ``concept_service.StaleSaveError``; the router maps it to a 409
    ("manuscript changed under you — reload")."""


class WriteRuleViolation(Exception):
    """An unaccepted AI fix tried to edit a non-AI (writer) block."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _next_stamp(prior: Optional[datetime]) -> datetime:
    """A strictly-increasing ``updated_at`` stamp (same contract as
    ``concept_service._next_stamp``).

    ``updated_at`` doubles as the CAS token for ``revert_ai_blocks`` — two writes
    must never share a stamp, but BSON truncates datetimes to MILLISECONDS (and
    mongomock does the same), so back-to-back writes (e.g. a writer autosave
    landing inside a revert's read→write window) CAN collide once stored, which
    would make a genuinely stale revert pass its CAS filter. Work at the stored
    resolution: truncate ``now`` to ms, and when it hasn't advanced past the
    stored stamp, bump the stored stamp by 1ms."""
    now = _now()
    now = now.replace(microsecond=(now.microsecond // 1000) * 1000)  # BSON ms resolution
    if prior is None:
        return now
    if prior.tzinfo is None:                       # real PyMongo reads are naive UTC
        prior = prior.replace(tzinfo=timezone.utc)
    if now <= prior:
        return prior + timedelta(milliseconds=1)
    return now


def _json_blocks(blocks: List[dict]) -> List[dict]:
    """Normalize any block reps to plain JSON-safe dicts (enum -> value)."""
    return [Block.model_validate(b).model_dump(mode="json") for b in blocks]


def _next_number(document_id) -> int:
    """Authoritative next version number: max existing number in doc_versions + 1.

    ``version_count`` on the manuscript is only a display cache (updated after
    insert) — deriving from it would reuse a number if a crash landed between a
    version insert and the counter update, silently corrupting diff/restore.
    """
    latest = db.db[VERSIONS].find_one({"document_id": document_id}, sort=[("number", -1)])
    return (latest["number"] + 1) if latest else 1


def get_or_create_manuscript(project_id) -> dict:
    """Idempotent: one manuscript per project (collection ``documents``)."""
    existing = db.db[DOCUMENTS].find_one({"project_id": project_id, "kind": "manuscript"})
    if existing:
        return existing
    doc = ManuscriptDoc(project_id=project_id)
    try:
        db.db[DOCUMENTS].insert_one(doc.model_dump(by_alias=True))
    except DuplicateKeyError:
        # A concurrent first access won the insert race (React StrictMode
        # double-fires the editor's first GET; sync handlers race in the
        # threadpool). The unique (project_id, kind) index rejected ours —
        # self-heal by returning the winner's document.
        pass
    return db.db[DOCUMENTS].find_one({"project_id": project_id, "kind": "manuscript"})


def _get_or_create(project_id, doc_kind: str = "manuscript") -> dict:
    """Resolve the versioned doc for a kind (spec §3.1 dispatcher).

    Lazy import: concept_service imports THIS module at top level (its
    auto-snapshot triggers call our shared helpers), so the reverse import
    must be function-local — the _record_ledger pattern. Never both at top.
    """
    if doc_kind == "manuscript":
        return get_or_create_manuscript(project_id)
    if doc_kind == "concept":
        from app.services import concept_service
        return concept_service.get_or_create_concept(project_id)
    raise ValueError(f"unknown doc kind: {doc_kind!r}")


def _doc_word_count(doc: dict) -> int:
    """The TRUE word count of a documents-collection doc, computed from its
    blocks — never the cached ``word_count`` field. The cache is a display
    convenience maintained best-effort (a second write after AI appends, cf.
    concept_service.append_ai_blocks); the auto-snapshot guard and version rows
    are DATA-SAFETY surfaces, so they must never under-fire or mis-record
    because a cache refresh lost a race (GW3.3 1a review fix)."""
    return sum(len(b.get("text", "").split()) for b in doc.get("blocks", []))


def _auto_snapshot_reason(doc: dict, new_word_count: int) -> Optional[tuple]:
    """(reason, name) for the rolling auto-snapshot triggers, or None (§3.2).

    Extracted from save_blocks so save_concept_blocks shares ONE policy.
    ``doc`` is the PRE-save documents-collection doc (manuscript or concept);
    ``new_word_count`` is the word count about to be written.

    * deletion_guard — the save drops >= max(50 words, 10%) of the stored doc,
      OR wipes it entirely (a full wipe of a small doc can't meet the threshold
      but is exactly the U2 disaster).
    * cadence — the newest version is older than the interval, or the doc has
      NEVER been versioned (bootstrap: day-one writing gets a safety net too).
      None policy (explicit): an undatable newest version never fires the
      cadence — nothing to age against.
    """
    stored_word_count = _doc_word_count(doc)   # truth, not the display cache
    dropped = stored_word_count - new_word_count
    if stored_word_count > 0 and (
        dropped == stored_word_count
        or dropped >= max(LARGE_DELETION_MIN_WORDS,
                          LARGE_DELETION_FRACTION * stored_word_count)
    ):
        return "deletion_guard", "before large deletion"
    latest_meta = db.db[VERSIONS].find_one(
        {"document_id": doc["_id"]}, {"created_at": 1}, sort=[("number", -1)])
    if latest_meta is None:
        if doc.get("blocks"):
            return "cadence", "autosave checkpoint"
        return None
    latest_created = latest_meta.get("created_at")
    if latest_created is not None and age_exceeds(
            latest_created, AUTO_SNAPSHOT_INTERVAL_MINUTES * 60):
        return "cadence", "autosave checkpoint"
    return None


def save_blocks(project_id, blocks: List[dict], *,
                expected_updated_at: Optional[datetime] = None) -> dict:
    """Autosave: validate blocks, enforce server origin authority, recompute wc.

    **Staleness precondition (Phase 4 J8, optional for Phase-1/2 compat).** When
    ``expected_updated_at`` is supplied, the write only lands if the stored
    ``updated_at`` still equals it; otherwise :class:`StaleSaveError` is raised
    and nothing is written to the MANUSCRIPT (a protective auto-snapshot version
    may still have been recorded before the refusal — harmless insurance; no
    pruning happens on a refused save). This is what stops a full-array editor
    autosave that serialized BEFORE an expand job ``$push``-ed its ai_draft
    blocks from deleting them. When omitted, the save is the historical
    unconditional PUT.

    The server is the **sole attribution authority**. The client cannot launder
    AI text into writer text (or vice versa) by editing the ``origin``/``job_id``
    attrs it posts up:

    * A block whose id already exists in the stored manuscript keeps its STORED
      origin and job_id — the incoming values are ignored.
    * A block whose id is new is writer prose by definition — origin forced to
      ``writer``, job_id ``None``.

    **Block-granular claiming (FDD §7.2, block-level fallback — sentence
    granularity deferred):** when an existing block's stored origin is
    ``ai_draft``/``ai_edit`` AND the incoming text differs from the stored text,
    the block flips *wholly* to ``origin=writer``, ``job_id=None`` — the writer
    has made those words theirs. The id is kept and the block is never split; the
    claim path never changes block structure. Unchanged AI blocks keep their
    origin; writer-block text edits never reattribute.

    Multi-session limitation (accepted under single-user LOCAL_MODE): a block
    deleted by a stale session and later re-added returns as ``writer`` — the
    authority guarantee is per-save, not across concurrent sessions.
    """
    manuscript = get_or_create_manuscript(project_id)
    stored = {b["id"]: b for b in manuscript.get("blocks", [])}
    try:
        validated = [Block.model_validate(b) for b in blocks]
    except ValidationError as e:
        raise ValueError(f"invalid block shape: {e}") from e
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
    word_count = sum(len(b.text.split()) for b in validated)
    # --- rolling auto-snapshot triggers (GW3 P0, UAT U2) -----------------------
    # ONE reason is selected (shared _auto_snapshot_reason — the same policy the
    # concept save now uses), then ONE snapshot call runs against the pre-save
    # state (the $set below has not run yet). The snapshot only touches
    # version_count, never updated_at, so the CAS token stays valid.
    auto = _auto_snapshot_reason(manuscript, word_count)
    auto_snapshotted = None
    if auto is not None:
        reason, name = auto
        auto_snapshotted = _snapshot_if_differs(
            project_id, name, kind=VersionKind.AUTO,
            auto_reason=reason, manuscript=manuscript,
        )
    # CAS write filter (concept_service.save_concept_blocks parity): with a
    # token, the $set only matches while updated_at is untouched — a moved
    # stamp (expand $push, another save) refuses instead of clobbering.
    write_filter: dict = {"_id": manuscript["_id"]}
    if expected_updated_at is not None:
        write_filter["updated_at"] = expected_updated_at
    result = db.db[DOCUMENTS].update_one(
        write_filter,
        {"$set": {
            "blocks": [b.model_dump(mode="json") for b in validated],
            "word_count": word_count,
            "updated_at": _next_stamp(manuscript.get("updated_at")),
        }},
    )
    if expected_updated_at is not None and result.matched_count == 0:
        raise StaleSaveError(
            "manuscript changed since it was read (expected_updated_at mismatch) "
            "— reload before saving"
        )
    # Prune only AFTER the write landed (review fix H): a refused save keeps its
    # protective snapshot (insurance is the point) but takes no destructive side
    # effect like evicting history rows.
    if auto_snapshotted is not None:
        _prune_auto_snapshots(manuscript["_id"])
    return db.db[DOCUMENTS].find_one({"_id": manuscript["_id"]})


def append_ai_blocks(project_id, texts: List[str], job_id: str,
                     ids: Optional[List[str]] = None):
    """Append ``origin=ai_draft`` paragraph blocks to the manuscript END (Phase 4
    §6, the J6 expand seam). Returns ``(updated_manuscript, new_block_ids)``.

    **Write shape — justification (mirrors concept_service.append_ai_blocks).**
    Expand runs on the JOB thread while the writer may be autosaving from the
    editor, so the append is a ``$push`` (``$each``) — never a read-modify-write
    full-array ``$set``, which would revert a writer save landing in the window.
    ``save_blocks`` cannot be reused for this: it forces every *new* id to
    ``origin=writer`` (server origin authority), so it can't insert AI-origin
    blocks. This is the minimal AI-append primitive for the manuscript; there was
    no existing one (save_blocks is the writer path; apply_span edits one block).

    ``texts`` MUST be pre-split paragraphs — an embedded ``\\n`` asserts (§6's
    no-``\\n`` rule; expand owns the ``split_paragraphs`` call). Unlike
    crystallize there is NO heading: expansion prose lands as bare tinted
    paragraphs directly in the manuscript.

    ``ids`` (P3 review F) lets the caller PRE-GENERATE the block ids so a
    failure AFTER the $push is distinguishable from one before it (the caller
    checks id presence instead of guessing from text — duplicate paragraphs
    can't false-positive). Once the $push lands, the word_count display-cache
    refresh is BEST-EFFORT (logged, never raised): the blocks are already on
    the manuscript, so failing the caller would misreport a landed append.
    """
    for text in texts:
        assert "\n" not in text, (
            "append_ai_blocks texts must be pre-split paragraphs (no '\\n'); "
            "use app.models.story.split_paragraphs"
        )
    if ids is not None and len(ids) != len(texts):
        raise ValueError("append_ai_blocks: ids/texts length mismatch")
    manuscript = get_or_create_manuscript(project_id)
    new_blocks = [
        Block(**({"id": ids[i]} if ids is not None else {}),
              type=BlockType.PARAGRAPH, origin=Origin.AI_DRAFT, text=text,
              job_id=job_id)
        for i, text in enumerate(texts)
    ]
    # the updated_at (CAS-token) bump rides ON the $push itself, so any revert
    # snapshot taken before this append misses its CAS filter afterwards
    db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"]},
        {"$push": {"blocks": {"$each": [b.model_dump(mode="json") for b in new_blocks]}},
         "$set": {"updated_at": _next_stamp(manuscript.get("updated_at"))}},
    )
    # word_count-only display-cache refresh from a re-read (never a full-blocks
    # $set — that would revert a concurrent writer save landing in the window).
    # BEST-EFFORT after the landed $push: a stale display cache is a cosmetic
    # miss the next save corrects; raising here would misreport the append.
    try:
        updated = db.db[DOCUMENTS].find_one({"_id": manuscript["_id"]})
        word_count = sum(len(b["text"].split()) for b in updated.get("blocks", []))
        db.db[DOCUMENTS].update_one(
            {"_id": manuscript["_id"]},
            {"$set": {"word_count": word_count}},
        )
    except Exception:
        logger.warning("append_ai_blocks: word_count refresh failed (non-fatal)",
                       exc_info=True)
    return (
        db.db[DOCUMENTS].find_one({"_id": manuscript["_id"]}),
        [b.id for b in new_blocks],
    )


def revert_ai_blocks(
    project_id,
    block_ids: List[str],
    expected_texts: List[str],
    new_texts: List[str],
    job_id: str,
):
    """Swap an expansion's inserted blocks for re-split pre-gate blocks (Phase 4
    §1.3, the J6 revert seam). Returns ``(updated_manuscript, new_block_ids)``.

    **Precondition (all-or-nothing).** Every id in ``block_ids`` must still exist
    in the manuscript with ``origin in (ai_draft, ai_edit)`` AND text equal to the
    matching ``expected_texts`` entry (the post-gate text, unchanged since insert).
    If the writer edited/claimed/deleted any of them — or the ids no longer carry
    that text (a prior revert already ran) — this raises ``StaleFixError`` (J7 →
    409) and writes NOTHING. Idempotence falls out: a second revert finds the ids
    gone / carrying pre-gate text and refuses.

    On success the ``block_ids`` set is removed and fresh ``origin=ai_draft`` blocks
    built from ``new_texts`` are inserted at the earliest removed index. ``job_id``
    is KEPT (reverting a repair does not change authorship); ids are fresh.

    **CAS guard (the write is conditional).** The check runs on a snapshot and the
    swap is a full-array ``$set`` — an unguarded write would silently clobber a
    writer autosave landing in the window (exactly the shape
    :func:`append_ai_blocks` rejects). The update filter therefore includes the
    snapshot's ``updated_at``; a miss (any write moved it) raises
    ``StaleFixError`` — J7 → 409 "manuscript changed under you — retry".

    Repositioning note (accepted): the re-split blocks land CONTIGUOUSLY at the
    earliest reverted block's position — a writer block inserted BETWEEN the
    expansion's blocks (without editing them) ends up AFTER the reverted run
    rather than interleaved.
    """
    manuscript = get_or_create_manuscript(project_id)
    snapshot_updated_at = manuscript.get("updated_at")
    blocks = manuscript.get("blocks", [])
    by_id = {b["id"]: (i, b) for i, b in enumerate(blocks)}

    if len(block_ids) != len(expected_texts):
        raise StaleFixError(
            "revert: block_ids/expected_texts length mismatch — result is malformed"
        )

    positions: List[int] = []
    for bid, expected in zip(block_ids, expected_texts):
        entry = by_id.get(bid)
        if entry is None:
            raise StaleFixError(
                f"revert unsafe: inserted block {bid} no longer exists "
                "(edited, claimed, or deleted since the expansion landed)"
            )
        idx, block = entry
        prior = Block.model_validate(block)  # coerces legacy origin too
        if prior.origin not in _AI_ORIGINS or prior.text != expected:
            raise StaleFixError(
                f"revert unsafe: inserted block {bid} changed since it landed "
                "(writer-edited/claimed) — revert is no longer safe"
            )
        positions.append(idx)

    insert_at = min(positions)
    remove = set(block_ids)
    fresh = [
        Block(type=BlockType.PARAGRAPH, origin=Origin.AI_DRAFT, text=text,
              job_id=job_id)
        for text in new_texts
    ]
    kept = [Block.model_validate(b) for b in blocks if b["id"] not in remove]
    # earliest removed index in the KEPT list is the count of survivors before it
    survivors_before = sum(1 for i, b in enumerate(blocks)
                           if i < insert_at and b["id"] not in remove)
    result = kept[:survivors_before] + fresh + kept[survivors_before:]

    word_count = sum(len(b.text.split()) for b in result)
    # Insurance snapshot before the full-array $set (review fix O): revert is
    # the same destructive write shape as apply_span/restore, so it gets the
    # same before-mutation safety net (disaster pool, never evicted by cadence).
    _snapshot_if_differs(project_id, "before revert", kind=VersionKind.AUTO,
                         auto_reason="deletion_guard", manuscript=manuscript)
    # CAS on the snapshot's updated_at: a writer save landing between the
    # precondition read and this write moves the stamp → the filter misses and
    # nothing is written (never clobber a save with a stale-read rebuild).
    write = db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"], "updated_at": snapshot_updated_at},
        {"$set": {
            "blocks": [b.model_dump(mode="json") for b in result],
            "word_count": word_count,
            "updated_at": _next_stamp(snapshot_updated_at),
        }},
    )
    if write.matched_count == 0:
        raise StaleFixError(
            "manuscript changed under you while reverting — retry the revert"
        )
    return (
        db.db[DOCUMENTS].find_one({"_id": manuscript["_id"]}),
        [b.id for b in fresh],
    )


def _insert_version(
    manuscript: dict, project_id, number: int, name: str, kind: str,
    blocks: List[dict], word_count: int, auto_reason: Optional[str] = None,
) -> dict:
    version = DocVersion(
        document_id=manuscript["_id"],
        project_id=project_id,
        number=number,
        name=name,
        kind=kind,
        blocks=blocks,
        word_count=word_count,
    )
    record = version.model_dump(by_alias=True)
    record["blocks"] = _json_blocks(record["blocks"])
    record["kind"] = version.kind.value
    if auto_reason is not None:
        # retention-pool tag for kind="auto" rows (review fix E); absent on
        # non-auto kinds and on legacy auto rows (which count as "cadence")
        record["auto_reason"] = auto_reason
    db.db[VERSIONS].insert_one(record)
    return db.db[VERSIONS].find_one({"_id": version.id})


_VERSION_INSERT_RETRIES = 5


def _insert_version_with_retry(
    manuscript: dict, project_id, name_fn, kind: str,
    blocks: List[dict], word_count: int, auto_reason: Optional[str] = None,
) -> dict:
    """Allocate the next version number and insert, retrying on a number
    collision (GW3 P0 review fixes B/C).

    ``_next_number`` reads max+1 without reserving it, and version inserts never
    touch the manuscript doc — so a concurrent snapshotter (autosave cadence vs
    accept-fix insurance, or a snapshot racing a restore) can steal the number
    between the read and the insert. The unique ``(document_id, number)`` index
    turns the loser's insert into ``DuplicateKeyError``; re-read and retry
    (bounded) instead of 500-ing the caller. ``name_fn(n)`` builds the row name
    from the number actually won.
    """
    for attempt in range(_VERSION_INSERT_RETRIES):
        n = _next_number(manuscript["_id"])
        try:
            return _insert_version(
                manuscript, project_id, n, name_fn(n), kind, blocks, word_count,
                auto_reason=auto_reason,
            )
        except DuplicateKeyError:
            if attempt == _VERSION_INSERT_RETRIES - 1:
                raise
    raise AssertionError("unreachable")  # pragma: no cover


def snapshot(project_id, name: Optional[str], kind: str = "manual",
             reason: Optional[str] = None, doc_kind: str = "manuscript") -> dict:
    """Copy current blocks into a new version; auto-name ``v{n}`` when empty.

    ``reason="replace_all"`` (a find-&-replace-all about to run) makes this an
    AUTO snapshot in its OWN retention pool (``auto_reason="replace_all"``, keep
    :data:`AUTO_REPLACE_ALL_KEEP`) rather than a never-pruned manual row — a
    replace-all storm can't pollute the manual history forever. Manual snapshots
    (no reason) stay ``kind="manual"`` and are never pruned.

    ``doc_kind`` (spec §3.1) selects which versioned doc — manuscript (default)
    or concept — to snapshot; the version stream is keyed on that doc's id.
    """
    manuscript = _get_or_create(project_id, doc_kind)
    auto_reason: Optional[str] = None
    if reason == "replace_all":
        kind = VersionKind.AUTO
        auto_reason = "replace_all"
    version = _insert_version_with_retry(
        manuscript, project_id, lambda n: name if name else f"v{n}", kind,
        # True count from blocks — a legacy doc may lack the cached field, and
        # a version row must record what it actually captured (1a review fix).
        manuscript["blocks"], _doc_word_count(manuscript), auto_reason=auto_reason,
    )
    db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"]}, {"$set": {"version_count": version["number"]}}
    )
    if auto_reason is not None:
        _prune_auto_snapshots(manuscript["_id"])  # keep the replace_all pool bounded
    return version


def list_versions(project_id, doc_kind: str = "manuscript") -> List[dict]:
    """Newest first, blocks excluded (summary fields only)."""
    manuscript = _get_or_create(project_id, doc_kind)
    cursor = (
        db.db[VERSIONS]
        .find({"document_id": manuscript["_id"]}, {"blocks": 0})
        .sort("number", -1)
    )
    return list(cursor)


def get_version(project_id, number, doc_kind: str = "manuscript") -> Optional[dict]:
    """A single version with blocks, or None if it does not exist."""
    manuscript = _get_or_create(project_id, doc_kind)
    return db.db[VERSIONS].find_one(
        {"document_id": manuscript["_id"], "number": number}
    )


def diff_versions(project_id, from_n, to_n, doc_kind: str = "manuscript") -> Optional[List[dict]]:
    """Block-level diff via difflib.SequenceMatcher over block texts.

    Returns ops ``{op: "same"|"del"|"add", text, origin}`` — same/del carry the
    from-version's origin, add carries the to-version's. None if either version
    is missing (the router 404s).
    """
    from_v = get_version(project_id, from_n, doc_kind=doc_kind)
    to_v = get_version(project_id, to_n, doc_kind=doc_kind)
    if from_v is None or to_v is None:
        return None

    from_blocks = from_v["blocks"]
    to_blocks = to_v["blocks"]
    matcher = difflib.SequenceMatcher(
        a=[b["text"] for b in from_blocks],
        b=[b["text"] for b in to_blocks],
        autojunk=False,
    )

    def _del(block):
        return {"op": "del", "text": block["text"], "origin": block["origin"]}

    def _add(block):
        return {"op": "add", "text": block["text"], "origin": block["origin"]}

    ops: List[dict] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i1, i2):
                block = from_blocks[k]
                # origin shown is the from-version's; same-text-different-origin
                # renders as `same` (Phase-2 attribution must revisit).
                ops.append({"op": "same", "text": block["text"], "origin": block["origin"]})
        elif tag == "delete":
            ops.extend(_del(from_blocks[k]) for k in range(i1, i2))
        elif tag == "insert":
            ops.extend(_add(to_blocks[k]) for k in range(j1, j2))
        elif tag == "replace":
            ops.extend(_del(from_blocks[k]) for k in range(i1, i2))
            ops.extend(_add(to_blocks[k]) for k in range(j1, j2))
    return ops


def _prune_auto_snapshots(document_id) -> int:
    """Delete ``kind="auto"`` versions beyond each retention pool's cap.

    Two independent pools (review fix E): routine ``cadence`` checkpoints keep
    the newest ``AUTO_SNAPSHOT_KEEP``; disaster snapshots
    (``auto_reason="deletion_guard"`` — large-deletion / revert insurance) keep
    the newest ``AUTO_DELETION_GUARD_KEEP`` — so ordinary writing can never
    evict the snapshot taken right before a catastrophe. Legacy auto rows
    without the field count as cadence. Only ``auto`` rows are ever removed —
    ``manual``/``restore``/``import`` history is never pruned. Rows are
    removed, never renumbered, so ``number`` stays strictly increasing.
    Returns the count pruned.
    """
    autos = list(
        db.db[VERSIONS]
        .find({"document_id": document_id, "kind": "auto"},
              {"_id": 1, "auto_reason": 1})
        .sort("number", -1)
    )
    guard = [v for v in autos if v.get("auto_reason") == "deletion_guard"]
    replace_all = [v for v in autos if v.get("auto_reason") == "replace_all"]
    # cadence = everything else (legacy rows without the field count as cadence).
    cadence = [v for v in autos
               if v.get("auto_reason") not in ("deletion_guard", "replace_all")]
    stale_ids = (
        [v["_id"] for v in cadence[AUTO_SNAPSHOT_KEEP:]]
        + [v["_id"] for v in guard[AUTO_DELETION_GUARD_KEEP:]]
        + [v["_id"] for v in replace_all[AUTO_REPLACE_ALL_KEEP:]]
    )
    if not stale_ids:
        return 0
    db.db[VERSIONS].delete_many({"_id": {"$in": stale_ids}})
    return len(stale_ids)


def _snapshot_if_differs(
    project_id, name: str, kind: VersionKind = VersionKind.MANUAL,
    auto_reason: Optional[str] = None, manuscript: Optional[dict] = None,
    doc_kind: str = "manuscript",
) -> Optional[dict]:
    """Snapshot current blocks as a ``{kind}`` version named ``v{n} — {name}``,
    but ONLY if they'd capture something not already saved: current blocks differ
    from the latest version's blocks, or no version exists yet and blocks are
    non-empty. Returns the created version dict, or None when nothing was needed.

    Extracted (behavior-preserving) from restore's inline auto-snapshot; shared
    by restore and apply_span as before-mutation insurance. ``kind`` defaults to
    ``MANUAL`` so existing call sites are unchanged; the rolling auto-snapshot
    machinery (GW3 P0) passes ``VersionKind.AUTO`` plus an ``auto_reason``
    retention-pool tag. Callers that already hold the manuscript (save_blocks,
    revert_ai_blocks) pass it via ``manuscript`` to skip the duplicate read —
    the snapshot then captures exactly the state the caller read.

    ``manuscript`` is the pre-read documents-collection doc for ANY kind
    (decision 3: the param name is kept for minimal churn even though a concept
    doc may be passed through it). When it is None, ``doc_kind`` (spec §3.1)
    selects which doc to read; when it is supplied, ``doc_kind`` is unused.
    """
    if manuscript is None:
        manuscript = _get_or_create(project_id, doc_kind)
    latest = db.db[VERSIONS].find_one(
        {"document_id": manuscript["_id"]}, sort=[("number", -1)]
    )
    if latest is None:
        if not manuscript["blocks"]:
            return None
    elif manuscript["blocks"] == latest["blocks"]:
        return None

    version = _insert_version_with_retry(
        manuscript, project_id, lambda n: f"v{n} — {name}",
        # True count from blocks (legacy docs may lack the cache — 1a review fix).
        kind.value, manuscript["blocks"], _doc_word_count(manuscript),
        auto_reason=auto_reason,
    )
    db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"]}, {"$set": {"version_count": version["number"]}}
    )
    return version


def apply_span(
    project_id,
    *,
    block_id: str,
    start: int,
    end: int,
    matched_text: str,
    new_text: str,
    job_id: Optional[str],
    actor: str,
    accepted: bool,
) -> dict:
    """Apply one anchored fix to a block.

    **Paragraph** blocks splice into up to three blocks: ``text[:start]``
    (original origin+job_id), ``new_text`` (origin=ai_edit, job_id=job_id),
    ``text[end:]`` (original origin+job_id). Empty segments are omitted —
    including the middle when ``new_text == ""`` (a deletion fix; provenance for
    the deletion lives in the before-fix snapshot + ledger, never as a ghost
    empty ai_edit block). Whole-block deletion (start=0, end=len, new_text="")
    removes the block entirely. The FIRST segment in document order keeps the
    original block id; later segments get fresh 12-hex ids. A whole-block replace
    (start=0, end=len) yields a single ai_edit block keeping the id.

    **Heading** blocks are never split (three heading blocks would triple the
    heading in a TOC/outline render): prefix + new_text + suffix are merged into
    a SINGLE heading keeping the id and level. A non-empty ``new_text`` marks the
    whole heading ``ai_edit`` (job_id stamped); a pure deletion keeps the
    original origin. Deleting a heading's whole text removes the block.

    Raises ``KeyError`` if the block is unknown, ``StaleFixError`` if the range
    is malformed/empty or the anchor no longer matches the block text, and
    ``WriteRuleViolation`` if an unaccepted AI fix targets a non-AI block.
    Auto-snapshots current blocks first (see _snapshot_if_differs). Returns the
    updated manuscript dict.
    """
    manuscript = get_or_create_manuscript(project_id)
    # CAS token captured at read time (parity with revert_ai_blocks). apply_span
    # is a read-modify-write over the WHOLE block array and runs on the auto-apply
    # job thread as well as the accept_fix handler, so a writer autosave (or an
    # expand $push) landing between this read and the $set below would be silently
    # clobbered by an unfiltered write — losing writer text or re-attributing
    # claimed prose. The write is filtered on this stamp and refuses (StaleFixError)
    # if anything moved it. `_snapshot_if_differs` below only touches version_count,
    # not updated_at, so the token stays valid across it absent a real race.
    snapshot_updated_at = manuscript.get("updated_at")
    blocks = manuscript.get("blocks", [])
    idx = next((i for i, b in enumerate(blocks) if b["id"] == block_id), None)
    if idx is None:
        raise KeyError(block_id)

    target = Block.model_validate(blocks[idx])  # coerces legacy origin too
    # Reject malformed ranges BEFORE the slice comparison: Python's forgiving
    # slicing turns inverted/negative/out-of-range offsets into "" which would
    # match an empty matched_text and splice duplicated or misplaced prose.
    if not matched_text or not (0 <= start <= end <= len(target.text)):
        raise StaleFixError(
            f"invalid anchor range for block {block_id}: [{start}:{end}] "
            f"(text length {len(target.text)}, matched_text length {len(matched_text)})"
        )
    if target.text[start:end] != matched_text:
        raise StaleFixError(
            f"anchor moved: block {block_id}[{start}:{end}] != matched_text"
        )
    if actor == "ai" and not accepted and target.origin not in _AI_ORIGINS:
        raise WriteRuleViolation(
            f"unaccepted AI fix may not edit {target.origin.value} block {block_id}"
        )

    _snapshot_if_differs(project_id, "autosaved before fix")

    prefix, suffix = target.text[:start], target.text[end:]
    if target.type == BlockType.HEADING:
        # A heading is one semantic unit — it CANNOT be split (three heading
        # blocks would triple it in any TOC/outline render). Merge prefix +
        # new_text + suffix into a single heading, keeping the id/level. An edit
        # (non-empty new_text) marks the whole heading ai_edit with the fix's
        # job_id; a pure deletion keeps the original origin (only original text
        # survives). Empty merged text (whole-heading deletion) drops the block.
        merged = prefix + new_text + suffix
        if merged:
            if new_text:
                seg_origin, seg_jid = Origin.AI_EDIT, job_id
            else:
                seg_origin, seg_jid = target.origin, target.job_id
            segments = [Block(id=target.id, type=BlockType.HEADING,
                              origin=seg_origin, text=merged,
                              level=target.level, job_id=seg_jid)]
        else:
            segments = []
    else:
        # Paragraph path: splice into up to three blocks. Empty segments are
        # dropped; whitespace-only prefix/suffix survive by design (truthiness) —
        # they are real inter-word spacing, not carcasses.
        parts = [
            (origin, text, jid)
            for origin, text, jid in (
                (target.origin, prefix, target.job_id),
                (Origin.AI_EDIT, new_text, job_id),
                (target.origin, suffix, target.job_id),
            )
            if text
        ]
        # the first segment in document order keeps the original id; others get
        # fresh ids. Empty parts (whole-block deletion) => no segments at all.
        segments = [
            Block(id=target.id if i == 0 else uuid4().hex[:12], type=target.type,
                  origin=origin, text=text, level=target.level, job_id=jid)
            for i, (origin, text, jid) in enumerate(parts)
        ]

    result = (
        [Block.model_validate(b) for b in blocks[:idx]]
        + segments
        + [Block.model_validate(b) for b in blocks[idx + 1:]]
    )
    word_count = sum(len(b.text.split()) for b in result)
    # CAS on the read-time stamp: a writer save / expand $push landing in the
    # read->write window moves updated_at, the filter misses, and nothing is
    # written (never clobber a concurrent write with a stale-read splice).
    write = db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"], "updated_at": snapshot_updated_at},
        {"$set": {
            "blocks": [b.model_dump(mode="json") for b in result],
            "word_count": word_count,
            "updated_at": _next_stamp(snapshot_updated_at),
        }},
    )
    if write.matched_count == 0:
        raise StaleFixError(
            "manuscript changed under you while applying this fix — retry"
        )
    return db.db[DOCUMENTS].find_one({"_id": manuscript["_id"]})


def restore(project_id, number, doc_kind: str = "manuscript") -> Optional[dict]:
    """Restore an old version as a NEW version (history only grows).

    If current blocks differ from the latest version's, auto-snapshot current
    first (insurance). Then append a ``restore`` version whose blocks are the
    old version's, and replace current blocks with them. Returns the manuscript.

    ``doc_kind`` (spec §3.1) selects manuscript (default) or concept; it threads
    into the version read and the pre-mutation insurance snapshot.
    """
    manuscript = _get_or_create(project_id, doc_kind)
    target = get_version(project_id, number, doc_kind=doc_kind)
    if target is None:
        return None

    # CAS token captured at read time (parity with apply_span, commit 4ff4691).
    # Restore overwrites the WHOLE block array; an unfiltered write would silently
    # clobber a writer autosave / expand $push landing between this read and the
    # $set below. `_snapshot_if_differs` only touches version_count, so the token
    # stays valid across it absent a real race.
    snapshot_updated_at = manuscript.get("updated_at")
    _snapshot_if_differs(project_id, "autosaved before restore", doc_kind=doc_kind)

    restore_blocks = _json_blocks(target["blocks"])
    restore_wc = target["word_count"]
    # CAS write FIRST (blocks only, NO version_count): only if it lands do we
    # record the restore-result version — a stale refusal must not leave an
    # orphaned "restored from vN" row in history. version_count is set LAST,
    # from the number the insert actually won: a concurrent snapshot can steal
    # a pre-allocated number WITHOUT bumping updated_at (version inserts don't
    # touch the manuscript doc), so the number is not final until the insert
    # succeeds (review fix B).
    write = db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"], "updated_at": snapshot_updated_at},
        {"$set": {
            "blocks": restore_blocks,
            "word_count": restore_wc,
            "updated_at": _next_stamp(snapshot_updated_at),
        }},
    )
    if write.matched_count == 0:
        raise StaleFixError(
            "manuscript changed under you while restoring — retry the restore"
        )
    version = _insert_version_with_retry(
        manuscript, project_id, lambda n: f"v{n} — restored from v{number}",
        "restore", restore_blocks, restore_wc,
    )
    db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"]},
        {"$set": {"version_count": version["number"]}},
    )
    return db.db[DOCUMENTS].find_one({"_id": manuscript["_id"]})


# --- per-story snapshot sync (GW 3.7 PR2, spec §6) ---------------------------


def build_export(project_id, *, exported_at: str,
                 source_label: Optional[str] = None) -> Optional[dict]:
    """Build the ``.gwstory`` export envelope for a project's manuscript, or
    ``None`` when the project or its manuscript is absent (the route 404s).

    Read-only: no AI, no ledger, no version write, no ``kind`` param (manuscript
    is the only exportable document in v1, spec §6.3). ``exported_at`` (an ISO-8601
    string) and the default ``source_label`` are supplied by the ROUTE so this
    helper stays deterministic/testable (Task 8). ``source_label`` falls back to
    the project title when the caller passes nothing.
    """
    try:
        project = db.db.projects.find_one({"_id": ObjectId(project_id)})
    except Exception:
        return None
    if not project:
        return None
    manuscript = db.db[DOCUMENTS].find_one(
        {"project_id": project_id, "kind": "manuscript"}
    )
    if not manuscript:
        return None
    label = source_label or project.get("title") or "Ghost Writer"
    return {
        "format": GWSTORY_FORMAT,
        "format_version": GWSTORY_FORMAT_VERSION,
        "exported_at": exported_at,
        "source_label": label,
        "project": {"id": project_id, "title": project.get("title", "")},
        "manuscript": {
            "kind": "manuscript",
            "blocks": _json_blocks(manuscript.get("blocks", [])),
            "word_count": _doc_word_count(manuscript),
        },
    }


def _create_project_for_import(file_pid, title: str, owner_id: str) -> str:
    """Create a project satisfying the full project schema (owner, timestamps,
    story-type defaults — the same shape the create-project surface writes),
    injecting the FILE's ``_id`` and title so identity round-trips across the baton
    (spec §6.4). A file id that isn't a valid ObjectId falls back to a fresh id."""
    now = _now()
    doc: dict = {
        "title": title,
        "genre": ["fiction"],
        "target_audience": "adult",
        "description": "Imported story.",
        "story_type": StoryType.SHORT_STORY.value,
        "total_word_count_min": 1000,
        "total_word_count_max": 15000,
        "owner_id": owner_id,
        "created_at": now,
        "updated_at": now,
        "deleted_at": None,
    }
    if file_pid:
        try:
            doc["_id"] = ObjectId(file_pid)  # preserve identity across the baton
        except Exception:
            pass
    result = db.db.projects.insert_one(doc)
    return str(result.inserted_id)


def _import_manuscript_bootstrap(project_id, incoming_blocks: List[dict],
                                 word_count: int, version_name: str) -> dict:
    """Create the project's manuscript doc with ``incoming_blocks`` as head plus an
    initial ``import`` version (number 1). Used by both the existing-project-with-
    no-doc and the unknown-project branches (spec §6.4)."""
    doc = ManuscriptDoc(project_id=project_id)
    record = doc.model_dump(by_alias=True)
    record["blocks"] = incoming_blocks
    record["word_count"] = word_count
    record["version_count"] = 1
    db.db[DOCUMENTS].insert_one(record)
    _insert_version(
        record, project_id, 1, version_name, VersionKind.IMPORT.value,
        incoming_blocks, word_count,
    )
    return db.db[DOCUMENTS].find_one({"_id": record["_id"]})


def import_story(payload, *, imported_at: str, owner_id: str,
                 source_label: Optional[str] = None) -> dict:
    """Land a ``.gwstory`` payload NON-DESTRUCTIVELY, matching by project ``_id``
    (spec §6.4). Never overwrites an existing manuscript's head.

    Branches:
    * project exists WITH a manuscript, incoming ≠ head → append a
      ``DocVersion(kind=import)``, head untouched → ``version_added``.
    * incoming == current head → ``no_change`` (head-only idempotency guard).
    * project exists but has NO manuscript doc → create it (incoming as head +
      initial import version) → ``version_added``.
    * project ``_id`` unknown → create the project (identity preserved) + its
      manuscript → ``story_created``.

    ``imported_at`` is the date string the route stamps into the version name;
    ``owner_id`` owns any newly-created project. Raises :class:`ImportValidationError`
    (→ 422, no partial write) on a bad format/version, an oversized file, or an
    invalid block. Adds NO AI call and NO ledger entry.
    """
    if not isinstance(payload, dict):
        raise ImportValidationError("Import file is not a valid .gwstory object.")
    if payload.get("format") != GWSTORY_FORMAT:
        raise ImportValidationError(
            'Unrecognized file — this is not a .gwstory export.'
        )
    if payload.get("format_version") != GWSTORY_FORMAT_VERSION:
        raise ImportValidationError(
            f"Unsupported .gwstory version {payload.get('format_version')!r} "
            f"(this build reads version {GWSTORY_FORMAT_VERSION})."
        )
    # Size cap — measure the serialized payload before touching the DB.
    try:
        size = len(json.dumps(payload).encode("utf-8"))
    except (TypeError, ValueError):
        raise ImportValidationError("Import file is not valid JSON.")
    if size > MAX_IMPORT_BYTES:
        raise ImportValidationError("Import file is too large (over 10 MB).")

    manuscript_in = payload.get("manuscript")
    if not isinstance(manuscript_in, dict):
        raise ImportValidationError("Import file has no manuscript.")
    raw_blocks = manuscript_in.get("blocks", [])
    if not isinstance(raw_blocks, list):
        raise ImportValidationError("Import file's manuscript is malformed.")
    if len(raw_blocks) > MAX_IMPORT_BLOCKS:
        raise ImportValidationError("Import file has too many blocks (over 20,000).")
    try:
        # Coerces legacy origin="ai" → ai_draft (Block._coerce_legacy_ai).
        validated = [Block.model_validate(b) for b in raw_blocks]
    except ValidationError as e:
        raise ImportValidationError(f"Import file has an invalid block: {e}") from e
    incoming_blocks = [b.model_dump(mode="json") for b in validated]
    word_count = sum(len(b.text.split()) for b in validated)

    project_meta = payload.get("project") or {}
    file_pid = project_meta.get("id")
    file_title = (project_meta.get("title") or "").strip() or "Imported story"
    label = payload.get("source_label") or source_label or "another writer"
    version_name = f"Imported from {label} — {imported_at}"

    # Match by project _id (the identity that travels in the file).
    project = None
    if file_pid:
        try:
            project = db.db.projects.find_one({"_id": ObjectId(file_pid)})
        except Exception:
            project = None

    if project is None:
        pid = _create_project_for_import(file_pid, file_title, owner_id)
        _import_manuscript_bootstrap(pid, incoming_blocks, word_count, version_name)
        return {"action": "story_created", "project_id": pid,
                "version_number": 1, "word_count": word_count}

    pid = str(project["_id"])
    manuscript = db.db[DOCUMENTS].find_one({"project_id": pid, "kind": "manuscript"})
    if manuscript is None:
        _import_manuscript_bootstrap(pid, incoming_blocks, word_count, version_name)
        return {"action": "version_added", "project_id": pid,
                "version_number": 1, "word_count": word_count}

    # Head-only idempotency guard (spec §6.4): incoming == current head → skip,
    # so a re-import of the same file never clutters History. An incoming file
    # matching an OLDER snapshot but differing from head IS still inserted.
    if manuscript.get("blocks", []) == incoming_blocks:
        return {"action": "no_change", "project_id": pid, "word_count": word_count}

    # Non-destructive: append an import version via the CAS-safe machinery; the
    # live head is untouched (never overwrite a recipient's draft).
    version = _insert_version_with_retry(
        manuscript, pid, lambda n: version_name, VersionKind.IMPORT.value,
        incoming_blocks, word_count,
    )
    db.db[DOCUMENTS].update_one(
        {"_id": manuscript["_id"]}, {"$set": {"version_count": version["number"]}}
    )
    return {"action": "version_added", "project_id": pid,
            "version_number": version["number"], "word_count": word_count}
