"""Canon fact persistence (Story Bible 2.0, Phase 3, canon-system plan §4).

Queue-gated CRUD over the ``canon_facts`` collection — the source of truth for
canon. The ONLY path from *AI output* into approved canon is propose -> approve;
the public create path (:func:`propose_fact`) refuses an approved-status insert.
Writer-typed facts (:func:`create_manual_fact`, GW 3.4) enter approved DIRECTLY
— a fact the writer typed IS the writer's decision, so it bypasses the queue the
way migration does (:func:`_import_approved`); the propose->approve gate exists
only to gate AI output, never the writer's own sentence.
Facts are immutable once DECIDED: editing an APPROVED fact creates a NEW fact
that ``supersedes`` it (approving that edit retires the old fact, both sides of
the audit chain set), while a still-PROPOSED fact — not yet decided — is
corrected in place. Migration (Task 5) uses the private :func:`_import_approved`.

Sync PyMongo throughout — every handler is a plain ``def``. No AI, no HTTP here
(retrieval/rendering is Task 3; the router is Task 9).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional

from bson import ObjectId
from bson.errors import InvalidId

from app.core.config import settings
from app.core.database import db
from app.services import ledger
from app.services.provider_factory import get_provider
from app.models.canon import (
    CanonAnswer,
    CanonFact,
    EntityType,
    FactSource,
    FactStatus,
    Importance,
    SourceKind,
)

logger = logging.getLogger(__name__)

COLLECTION = "canon_facts"

# Similarity at/above this ratio flags a possible duplicate at proposal time.
DEDUPE_THRESHOLD = 0.6

_WS = re.compile(r"\s+")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slugify(entity_name: Optional[str]) -> Optional[str]:
    """Normalize a display name to a slug: lowercase, collapse internal
    whitespace, spaces -> hyphens. ``None`` name -> ``None`` slug.

    "Mina Park" and "mina  park" both -> "mina-park".
    """
    if entity_name is None:
        return None
    collapsed = _WS.sub(" ", entity_name.strip()).lower()
    if not collapsed:
        return None
    return collapsed.replace(" ", "-")


def _coll():
    return db.db[COLLECTION]


def _insert(fact: CanonFact) -> dict:
    _coll().insert_one(fact.model_dump())
    return get_fact(fact.id)


# --- dedupe hint -------------------------------------------------------------


def _dedupe_hint(project_id: str, text: str, entity_slug: Optional[str],
                 entity_type: EntityType,
                 exclude_id: Optional[str] = None) -> Optional[str]:
    """Vector-free, deterministic near-duplicate hint computed at proposal time.

    Compare ``text`` against APPROVED facts sharing ``entity_slug``; with no
    slug (or no slug-mates) fall back to approved facts of the same
    ``entity_type``. Return the id of the most similar match whose ratio is
    >= :data:`DEDUPE_THRESHOLD`, else ``None``.

    ``exclude_id`` (D2): drop this fact id from BOTH candidate queries — an
    edit's successor must never flag its own predecessor (the old text is
    trivially similar to its own edit and would always false-positive).
    Excluding at the QUERY level, not by post-filtering, lets the
    slug -> entity_type fallback fire correctly when the excluded fact was the
    only slug-mate.
    """
    base: Dict[str, Any] = {
        "project_id": project_id, "status": FactStatus.APPROVED.value,
    }
    if exclude_id is not None:
        base["id"] = {"$ne": exclude_id}
    candidates: List[dict] = []
    if entity_slug:
        candidates = list(_coll().find({**base, "entity_slug": entity_slug}))
    if not candidates:
        candidates = list(_coll().find({**base, "entity_type": entity_type.value}))

    best_id: Optional[str] = None
    best_ratio = 0.0
    for cand in candidates:
        ratio = SequenceMatcher(None, text, cand.get("text", "")).ratio()
        if ratio >= DEDUPE_THRESHOLD and ratio > best_ratio:
            best_ratio = ratio
            best_id = cand["id"]
    return best_id


# --- create (queue-gated) ----------------------------------------------------


def propose_fact(
    project_id: str,
    entity_type: EntityType,
    text: str,
    *,
    entity_name: Optional[str] = None,
    importance: Importance = Importance.NORMAL,
    effective_from: Optional[int] = None,
    source: Optional[FactSource] = None,
    supersedes: Optional[str] = None,
    status: Optional[FactStatus] = None,
    quote_verified: bool = True,
    ledger_entry_id: Optional[str] = None,
) -> dict:
    """Add a fact to the review queue as ``proposed`` and return the stored doc.

    Queue-only invariant: this public path refuses any non-proposed status (in
    particular ``approved``) — nothing enters approved canon except via
    :func:`approve_fact`. ``entity_slug`` and ``dedupe_hint`` are set here.
    ``quote_verified`` is set False by extraction when the model's supporting
    quote was not found verbatim in the source (flagged, never dropped).
    ``ledger_entry_id`` is the extraction call's ledger row (Task 9.5), carried
    onto the fact so approve/reject can record the decision there; ``None`` for
    manual/migration facts.
    """
    if status is not None and status != FactStatus.PROPOSED:
        raise ValueError(
            "propose_fact only creates proposed facts; approval is the only "
            "path into canon (use approve_fact)"
        )

    text = _validated_text(text)   # typed 422 signal before any construction
    slug = _slugify(entity_name)
    fact = CanonFact(
        project_id=project_id,
        entity_type=entity_type,
        entity_name=entity_name,
        entity_slug=slug,
        text=text,
        status=FactStatus.PROPOSED,
        importance=importance,
        effective_from=effective_from,
        source=source or FactSource(kind=SourceKind.MANUAL),
        supersedes=supersedes,
        quote_verified=quote_verified,
        ledger_entry_id=ledger_entry_id,
        dedupe_hint=_dedupe_hint(project_id, text, slug, entity_type,
                                 exclude_id=supersedes),
    )
    return _insert(fact)


def _import_approved(
    project_id: str,
    entity_type: EntityType,
    text: str,
    *,
    entity_name: Optional[str] = None,
    importance: Importance = Importance.NORMAL,
    effective_from: Optional[int] = None,
    source: Optional[FactSource] = None,
    imported_raw: Optional[dict] = None,
) -> dict:
    """Migration-only approved insert (Task 5). Private by convention — the
    public API must NOT expose an approved-insert. Sets status=APPROVED and
    ``decided_at``; defaults the source kind to MIGRATION.
    """
    slug = _slugify(entity_name)
    fact = CanonFact(
        project_id=project_id,
        entity_type=entity_type,
        entity_name=entity_name,
        entity_slug=slug,
        text=text,
        status=FactStatus.APPROVED,
        importance=importance,
        effective_from=effective_from,
        source=source or FactSource(kind=SourceKind.MIGRATION),
        decided_at=_now(),
        imported_raw=imported_raw,
    )
    return _insert(fact)


def create_manual_fact(
    project_id: str,
    entity_type: EntityType,
    text: str,
    *,
    entity_name: Optional[str] = None,
    importance: Importance = Importance.NORMAL,
    effective_from: Optional[int] = None,
) -> dict:
    """Writer-typed born-APPROVED insert (GW 3.4 D1). A THIRD, deliberate create
    path — neither :func:`propose_fact` (which refuses approved-status inserts,
    the AI queue gate) nor :func:`_import_approved` (migration-only, private).

    The writer's typed sentence IS the writer's decision, so it enters canon
    directly: ``status=APPROVED``, ``decided_at`` stamped, ``source`` MANUAL,
    ``quote_verified=True`` (no extraction to verify against), and
    ``ledger_entry_id=None`` (no AI call birthed it). ``entity_slug`` and the
    non-blocking ``dedupe_hint`` are computed exactly as at proposal time — the
    hint is surfaced to the writer as a "similar to:" note but NEVER blocks the
    insert (the writer decides; retire is right there if it's a real duplicate).

    ``text`` is validated up front (:func:`_validated_text`) so an empty/JSON-blob
    body raises a plain ``ValueError`` the router turns into a 422 before any
    model construction.
    """
    text = _validated_text(text)
    slug = _slugify(entity_name)
    fact = CanonFact(
        project_id=project_id,
        entity_type=entity_type,
        entity_name=entity_name,
        entity_slug=slug,
        text=text,
        status=FactStatus.APPROVED,
        importance=importance,
        effective_from=effective_from,
        source=FactSource(kind=SourceKind.MANUAL),
        decided_at=_now(),
        quote_verified=True,
        ledger_entry_id=None,
        dedupe_hint=_dedupe_hint(project_id, text, slug, entity_type),
    )
    return _insert(fact)


# --- edit: in place while queued, supersede once approved ---------------------


class FactTextError(ValueError):
    """Fact text failed input validation (blank / JSON blob). A distinct type so
    routers can map bad INPUT to 422 without sniffing message strings — every
    other ``ValueError`` out of this module is a state refusal (404/409)."""


def _validated_text(text: str) -> str:
    """Mirror :class:`CanonFact`'s text validator for the in-place edit path
    (which ``$set``s fields directly and never constructs the model)."""
    v = text.strip()
    if not v:
        raise FactTextError("fact text must be non-empty")
    if v.startswith("{") and v.endswith("}"):
        raise FactTextError("fact text must be prose, not a JSON blob")
    return v


def _edit_proposed_in_place(old: dict, new_text: str, *,
                            entity_name: Optional[str],
                            importance: Optional[Importance],
                            effective_from: Optional[int]) -> Optional[dict]:
    """Correct a still-queued proposal in place (conditional on it STILL being
    proposed — race-consistent with the decision transitions). ``entity_slug``
    and ``dedupe_hint`` are recomputed from the new values; ``ledger_entry_id``
    is untouched. ``None`` if the fact got decided mid-edit."""
    name = entity_name if entity_name is not None else old.get("entity_name")
    slug = _slugify(name)
    text = _validated_text(new_text)
    fields: Dict[str, Any] = {
        "text": text,
        "entity_name": name,
        "entity_slug": slug,
        "dedupe_hint": _dedupe_hint(
            old["project_id"], text, slug, EntityType(old["entity_type"]),
            exclude_id=old.get("supersedes"),
        ),
    }
    if importance is not None:
        fields["importance"] = importance.value
    if effective_from is not None:
        fields["effective_from"] = effective_from
    return _transition(old["id"], FactStatus.PROPOSED, fields)


def _closed_history(old: dict) -> ValueError:
    return ValueError(
        f"cannot edit a {old['status']} fact: {old['id']} — it is closed "
        "history (edit its live replacement instead)"
    )


def edit_fact(fact_id: str, new_text: str, *,
              entity_name: Optional[str] = None,
              importance: Optional[Importance] = None,
              effective_from: Optional[int] = None,
              source: Optional[FactSource] = None) -> dict:
    """Edit a fact. Two routes, split on the target's status:

    * **PROPOSED** — corrected IN PLACE (same fact id, one queue card): a
      queued proposal is not decided, and immutability starts at decision
      time. text / entity_name / importance / effective_from are updated;
      ``entity_slug`` and ``dedupe_hint`` are recomputed. ``ledger_entry_id``
      is KEPT: the fact's identity persists (it is still the row born from
      that extraction call), so approve/reject keep recording outcomes on the
      extraction ledger entry after a queue correction.
    * **APPROVED** — the supersede chain: a NEW proposed fact with
      ``supersedes=<old id>``; the old fact is untouched until the edit is
      approved (see :func:`approve_fact`).

    Rejected and retired facts are closed history — refused (ValueError).
    Contract for a decision landing mid-edit: the in-place conditional misses,
    the fact is re-read once, and the edit re-routes honestly — now-approved
    falls through to the supersede path, now-rejected/retired raises like any
    other closed-history target.
    """
    new_text = _validated_text(new_text)   # bad input fails before state checks
    old = get_fact(fact_id)
    if old is None:
        raise ValueError(f"fact not found: {fact_id}")
    if old["status"] in (FactStatus.REJECTED.value, FactStatus.RETIRED.value):
        raise _closed_history(old)

    if old["status"] == FactStatus.PROPOSED.value:
        updated = _edit_proposed_in_place(
            old, new_text, entity_name=entity_name,
            importance=importance, effective_from=effective_from,
        )
        if updated is not None:
            return updated
        # Decided mid-edit — re-read and re-route honestly.
        old = get_fact(fact_id)
        if old is None:
            raise ValueError(f"fact not found: {fact_id}")
        if old["status"] != FactStatus.APPROVED.value:
            raise _closed_history(old)

    name = entity_name if entity_name is not None else old.get("entity_name")
    return propose_fact(
        old["project_id"],
        EntityType(old["entity_type"]),
        new_text,
        entity_name=name,
        importance=importance or Importance(old.get("importance", Importance.NORMAL.value)),
        effective_from=effective_from if effective_from is not None else old.get("effective_from"),
        source=source or FactSource(kind=SourceKind.MANUAL),
        supersedes=fact_id,
    )


def edit_approved_fact(fact_id: str, new_text: str, *,
                       entity_name: Optional[str] = None,
                       importance: Optional[Importance] = None,
                       effective_from: Optional[int] = None) -> dict:
    """One writer step to correct an APPROVED fact (GW 3.4 D2): supersede +
    auto-approve, composed over the two battle-tested halves —
    :func:`edit_fact` (which routes an APPROVED target to a supersede proposal)
    then :func:`approve_fact` (F-first, heal-forward). Underneath it is the
    exact chain every AI edit takes; from the Canon Book it is one step.

    Provenance is honest by construction: the successor is writer-authored, so
    its ``source`` is MANUAL with ``ref=edit-of:<old_id>`` and
    ``ledger_entry_id=None`` (no AI call birthed it); the retired original keeps
    its extraction source, and the supersede chain records the history.

    Returns the APPROVED successor on success. If :func:`approve_fact` refuses
    (a concurrent edit won the supersede race), returns the still-PROPOSED
    successor — its ``status`` IS the refusal marker the router turns into a 409
    naming the state. The refused successor is LEFT STANDING as an ordinary
    queue card the writer can settle; it is NEVER auto-rejected, because
    rejecting a pending replacement can orphan the retired fact it supersedes
    (the reject-guard rationale). Raises ``FactTextError`` for bad input,
    ``ValueError`` for a missing fact or any non-APPROVED target — a PROPOSED
    fact is the queue's to edit and must never be silently approved by this
    path. Refusal messages are writer-facing: the router surfaces them verbatim
    as the 409 detail.

    Crash healing: approve_fact's F-first window can strand an APPROVED
    successor while this fact was never retired. The writer's natural retry
    after such a failure is re-entering HERE (another edit of the same fact),
    not ``approve_fact(F)`` — so before minting a second successor this path
    detects the stranded one, completes the interrupted retire, and refuses
    against the healed (now retired) state. Without this, every crash-retry
    would leave two permanently-live versions of the slot.
    """
    text = _validated_text(new_text)   # bad input fails before state checks
    old = get_fact(fact_id)
    if old is None:
        raise ValueError(f"fact not found: {fact_id}")
    if old["status"] == FactStatus.APPROVED.value:
        stranded = _coll().find_one(
            {"project_id": old["project_id"], "supersedes": fact_id,
             "status": FactStatus.APPROVED.value},
            {"_id": 0, "id": 1},
        )
        if stranded is not None:
            approve_fact(stranded["id"])   # heal-forward: retires this fact
            old = get_fact(fact_id)
    if old["status"] != FactStatus.APPROVED.value:
        if old["status"] == FactStatus.PROPOSED.value:
            raise ValueError(
                "This fact is still proposed; edit it in the review queue "
                "instead."
            )
        raise ValueError(
            f"This fact is {old['status']}; its history is closed — edit its "
            "live replacement instead."
        )
    successor = edit_fact(
        fact_id, text,
        entity_name=entity_name, importance=importance,
        effective_from=effective_from,
        source=FactSource(kind=SourceKind.MANUAL, ref=f"edit-of:{fact_id}"),
    )
    approved = approve_fact(successor["id"])
    # status is the refusal marker: an approved successor is the success path; a
    # lost race leaves the successor PROPOSED (an ordinary queue card), never
    # rejected — the router reads status to choose 200 vs 409.
    return approved if approved is not None else get_fact(successor["id"])


# --- decisions ---------------------------------------------------------------
#
# Contract: every decision is a CONDITIONAL transition (filter includes the
# required source status). A decision that does not apply — unknown id, wrong
# current status, or a lost supersede race — returns ``None`` and changes
# nothing. Callers must treat ``None`` as "refused, re-read the fact".


def _transition(fact_id: str, from_status: FactStatus,
                fields: Dict[str, Any]) -> Optional[dict]:
    """Atomically move a fact out of ``from_status``. ``None`` if the fact is
    missing or not in that status (race-free in sync PyMongo: the status check
    and the write are one ``update_one``)."""
    result = _coll().update_one(
        {"id": fact_id, "status": from_status.value}, {"$set": fields}
    )
    if result.matched_count == 0:
        return None
    return get_fact(fact_id)


def _record_decision(fact: dict, action: str,
                     reason: Optional[str] = None) -> None:
    """Append an approve/reject/retire outcome event to the fact's extraction
    ledger entry (Task 9.5 — roadmap Phase-3 criterion 5: "ledger records the
    rejection"). ``action`` is a ledger outcome verb (``accepted`` for approve,
    ``rejected`` for reject, ``retired`` for a manual retire — D3). Facts
    without a ``ledger_entry_id`` (manual / migration) are a silent no-op.
    Best-effort like :func:`_flag_canon_overflow`:
    a ledger failure MUST NEVER fail the decision the caller already committed."""
    entry_id = fact.get("ledger_entry_id")
    if not entry_id:
        return
    event: Dict[str, Any] = {"fact_id": fact["id"], "action": action}
    if reason:
        event["reason"] = reason
    try:
        ledger.set_outcome(entry_id, event)
    except Exception:
        logger.warning(
            "failed to record canon %s outcome on ledger entry %s (telemetry "
            "only; the decision stands)", action, entry_id, exc_info=True,
        )


def approve_fact(fact_id: str) -> Optional[dict]:
    """Approve a PROPOSED fact into canon; ``None`` if refused.

    Order matters for the concurrent-reject race: the new fact (F) is
    transitioned PROPOSED->APPROVED **first**, and only then is a superseded
    fact (A) retired. If a competing reject of F slips in, either it wins first
    (F->REJECTED, and this approval's F-transition no-ops, leaving A untouched)
    or this approval wins first (F->APPROVED, and the reject's transition
    no-ops). Retiring A before approving F — the old order — could leave A
    RETIRED pointing at a fact the reject then flipped to REJECTED: A orphaned
    out of canon with no live successor.

    If F ``supersedes`` A, A is retired only from ``approved``; a competing edit
    that already replaced A makes this approval refuse (F rolled back to
    proposed) so two live versions can never result.

    Crash safety: F-first opens a window where F is APPROVED but A has not yet
    been retired (process/DB death between the two writes) — two live facts for
    one slot. This is HEALED FORWARD on the next ``approve_fact(F)`` retry: F is
    found already approved, so we complete the interrupted retire (A -> RETIRED,
    superseded_by=F) and return the approved F. If A is already retired (the
    normal completed state) the retire no-ops and F is returned as an idempotent
    success. Only a genuinely un-approvable F (rejected/retired — e.g. a
    concurrent reject won) is a real no-op (``None``).
    """
    fact = get_fact(fact_id)
    if fact is None:
        return None

    old_id = fact.get("supersedes")

    if fact["status"] != FactStatus.PROPOSED.value:
        # F is not proposed. A rejected/retired F is genuinely un-approvable (a
        # concurrent reject won, or F was itself later superseded) -> real
        # no-op. An already-APPROVED F is an idempotent success ONLY where a
        # supersede chain exists to confirm/heal; a plain re-approve with no
        # supersede target has nothing to heal and stays a no-op so the caller
        # can report the double-approve.
        if fact["status"] != FactStatus.APPROVED.value or not old_id:
            return None
        # F is approved and supersedes A. HEAL FORWARD: if the retire of A never
        # landed (A still APPROVED — the crash interim between F-approve and
        # A-retire), complete it now so the slot never keeps two live facts.
        healed = _transition(old_id, FactStatus.APPROVED, {
            "status": FactStatus.RETIRED.value,
            "superseded_by": fact_id,
            "decided_at": _now(),
        })
        if healed is not None:
            # The original run died before _record_decision (line ~429), so the
            # 'accepted' outcome was never recorded. Record it now, exactly once
            # (the pure-idempotent branch below — A already retired — stays silent
            # because that run DID reach _record_decision). Phase-3 criterion 5.
            _record_decision(fact, "accepted")
            return fact  # crash interim completed on retry
        # The retire didn't apply. Idempotent success only if A is already
        # retired pointing at F (the normal completed state); otherwise A is
        # missing or was superseded by a different fact — not our chain, refuse.
        old = get_fact(old_id)
        if old is not None and old.get("superseded_by") == fact_id:
            return fact
        return None

    # F FIRST: the atomic PROPOSED->APPROVED. A concurrent reject that already
    # won makes this no-op (None) and we refuse WITHOUT touching A.
    approved = _transition(fact_id, FactStatus.PROPOSED, {
        "status": FactStatus.APPROVED.value,
        "decided_at": _now(),
    })
    if approved is None:
        return None

    if old_id:
        retired = _transition(old_id, FactStatus.APPROVED, {
            "status": FactStatus.RETIRED.value,
            "superseded_by": fact_id,
            "decided_at": _now(),
        })
        if retired is None:
            # A wasn't approved-and-retirable. Allowed only for the crash-retry
            # heal case: WE already retired A pointing at F. Anything else — a
            # competing edit already superseded A — must not leave two live
            # versions, so roll F back to proposed and refuse.
            old = get_fact(old_id)
            if old is None or old.get("superseded_by") != fact_id:
                _transition(fact_id, FactStatus.APPROVED, {
                    "status": FactStatus.PROPOSED.value,
                    "decided_at": None,
                })
                return None

    _record_decision(approved, "accepted")
    return approved


def reject_fact(fact_id: str, reason: Optional[str] = None) -> Optional[dict]:
    """Reject a PROPOSED fact; ``None`` if refused (missing / not proposed).
    Kept queryable (for extraction tuning) but never in the approved list. An
    optional ``reason`` is persisted as ``rejection_reason`` (decided-rejection
    context surfaced to the writer / extraction tuning); omitted when blank so a
    reasonless reject leaves no empty field.

    Raises ``ValueError`` when the fact is the pending replacement of an
    already-RETIRED fact (the crash-retry interim: A retired with
    ``superseded_by`` pointing here while this fact is still proposed).
    Rejecting it would orphan A out of canon with no live successor — the
    escape is approving this fact, which heals the chain. The guard is a read
    before the conditional transition (two documents can't share one
    ``update_one`` filter); the residual window is the same crash window that
    creates the interim state, and the approve-side retry heals it."""
    blocker = _coll().find_one(
        {"superseded_by": fact_id, "status": FactStatus.RETIRED.value},
        _NO_OBJECTID,
    )
    if blocker is not None:
        raise ValueError(
            "this proposal is the pending replacement for a retired fact "
            f"(\"{(blocker.get('text') or '')[:80]}\"); rejecting it would "
            "orphan that fact with no live successor — approve it to complete "
            "the replacement"
        )
    fields: Dict[str, Any] = {
        "status": FactStatus.REJECTED.value,
        "decided_at": _now(),
    }
    if reason:
        fields["rejection_reason"] = reason
    rejected = _transition(fact_id, FactStatus.PROPOSED, fields)
    if rejected is not None:
        _record_decision(rejected, "rejected", reason)
    return rejected


def retire_fact(fact_id: str) -> Optional[dict]:
    """Manually retire an APPROVED fact (no replacement); ``None`` if refused
    (missing / not approved).

    On a successful retire, record a ``retired`` outcome event on the fact's
    extraction ledger entry (D3) — a silent no-op for manual/migration facts
    (``ledger_entry_id=None``), and best-effort so a ledger failure never fails
    the retire that already committed. (Deliberate non-goal: ``approve_fact``'s
    supersede-retire of the old fact stays unrecorded — D3 wires only the
    writer-initiated manual retire.)"""
    retired = _transition(fact_id, FactStatus.APPROVED, {
        "status": FactStatus.RETIRED.value,
        "decided_at": _now(),
    })
    if retired is not None:
        _record_decision(retired, "retired")
    return retired


# --- reads -------------------------------------------------------------------
#
# All reads project out Mongo's raw ``_id`` (ObjectId) — facts are keyed by the
# model's ``id`` field, and ObjectIds must never reach a JSON encoder.

_NO_OBJECTID = {"_id": 0}


def get_fact(fact_id: str) -> Optional[dict]:
    return _coll().find_one({"id": fact_id}, _NO_OBJECTID)


def list_proposed(project_id: str) -> List[dict]:
    """The review queue: facts awaiting a decision, oldest first."""
    return list(_coll().find(
        {"project_id": project_id, "status": FactStatus.PROPOSED.value},
        _NO_OBJECTID,
    ).sort("created_at", 1))


def list_approved(project_id: str) -> List[dict]:
    """Approved canon facts, oldest first."""
    return list(_coll().find(
        {"project_id": project_id, "status": FactStatus.APPROVED.value},
        _NO_OBJECTID,
    ).sort("created_at", 1))


def list_facts_grouped_by_entity(project_id: str) -> List[dict]:
    """Approved canon grouped by entity for the browse view — prose ``text``
    only, no JSON on screen (a phase criterion).

    Facts with an ``entity_slug`` group by that slug; slug-less facts bucket by
    ``entity_type``. Groups are ordered by first appearance; facts within a
    group keep insertion (created_at) order.
    """
    groups: "Dict[str, dict]" = {}
    for fact in list_approved(project_id):
        slug = fact.get("entity_slug")
        key = slug if slug else f"type:{fact['entity_type']}"
        group = groups.get(key)
        if group is None:
            group = {
                "entity_slug": slug,
                "entity_name": fact.get("entity_name"),
                "entity_type": fact["entity_type"],
                "facts": [],
            }
            groups[key] = group
        group["facts"].append({
            "id": fact["id"],
            "text": fact["text"],
            "importance": fact.get("importance"),
            "effective_from": fact.get("effective_from"),
        })
    return list(groups.values())


# --- retrieval layer (Task 3) ------------------------------------------------
#
# There is NO vector search. The whole APPROVED canon renders into one
# deterministic, byte-stable, budget-guarded prompt block (prompt-cache
# friendly). The embedded-Chroma adapter is DEFERRED — everything here is
# Mongo-only. Callers of retrieve_facts never learn there is no search.

# Byte-stable order (prompt-cache invariant): importance desc (critical first)
# -> entity_slug -> created_at -> id. All keys total; a missing entity_slug
# sorts as "" (empty string, i.e. before any real slug).
_IMPORTANCE_RANK = {
    Importance.CRITICAL.value: 0,
    Importance.NORMAL.value: 1,
    Importance.MINOR.value: 2,
}

def _created_key(value: Optional[datetime]) -> float:
    """Total, mix-safe sort key for created_at. Real PyMongo (no tz_aware)
    returns NAIVE datetimes while fresh writes in this process may be AWARE —
    comparing the two raises TypeError, so normalize everything to a UTC
    timestamp (naive values are stored as UTC). Missing/None (legacy docs)
    sorts first as 0.0."""
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _sort_key(doc: dict):
    return (
        _IMPORTANCE_RANK.get(doc.get("importance"), _IMPORTANCE_RANK[Importance.NORMAL.value]),
        doc.get("entity_slug") or "",
        _created_key(doc.get("created_at")),
        doc["id"],
    )


def _approved_query(project_id: str, scene_ceiling: Optional[int] = None,
                    entity_slugs: Optional[Iterable[str]] = None,
                    include_global: bool = False) -> dict:
    """Mongo filter for approved facts, with scene ceiling and entity scope
    applied IN THE QUERY (not Python post-filtering).

    ``include_global`` widens an entity-scoped query to ALSO match the project's
    nameless/global facts (``entity_slug`` is None — world rules, timeline
    events, style guardrails, unnamed relationships). It has no effect when
    ``entity_slugs`` is None (whole canon already includes them)."""
    q: Dict[str, Any] = {
        "project_id": project_id,
        "status": FactStatus.APPROVED.value,
    }
    if scene_ceiling is not None:
        # true as of the scene: effective_from <= ceiling OR unset (true from
        # the beginning).
        q["$or"] = [
            {"effective_from": {"$lte": scene_ceiling}},
            {"effective_from": None},
        ]
    if entity_slugs is not None:
        slugs = list(entity_slugs)
        if include_global and None not in slugs:
            slugs.append(None)  # $in [None] matches nameless (entity_slug=None) facts
        q["entity_slug"] = {"$in": slugs}
    return q


def _fetch_sorted_docs(project_id: str, *, scene_ceiling: Optional[int] = None,
                       entity_slugs: Optional[Iterable[str]] = None,
                       include_global: bool = False) -> List[dict]:
    docs = list(_coll().find(
        _approved_query(project_id, scene_ceiling, entity_slugs, include_global),
        _NO_OBJECTID,
    ))
    docs.sort(key=_sort_key)
    return docs


# The parse contract for the ``[fact:<id>]`` line prefix _render_line writes. The
# id is captured up to the closing ']', so an id containing ':' is still matched
# (today's ids are uuid4().hex — colon-free — but matching the FULL bracket body
# keeps this robust to any future id shape _render_line can emit). Public: the
# table pipeline's citation validator reuses this instead of a private copy.
_BLOCK_FACT_ID_RE = re.compile(r"\[fact:([^\]]+)\]")


def extract_fact_ids(block: str) -> set:
    """The set of fact ids embedded in a rendered canon block — the ``[fact:<id>]``
    line prefixes :func:`_render_line` writes. One source of truth for parsing the
    render format (see :data:`_BLOCK_FACT_ID_RE`)."""
    return set(_BLOCK_FACT_ID_RE.findall(block or ""))


def _render_line(doc: dict) -> str:
    """One fact -> one line (§5, exact). The ``[fact:{id}]`` prefix is the parse
    contract; a single regex must extract ids from every line."""
    fid = doc["id"]
    etype = doc["entity_type"]
    text = doc["text"]
    name = doc.get("entity_name")
    if name:
        return f"[fact:{fid}] ({etype}: {name}) {text}"
    importance = doc.get("importance", Importance.NORMAL.value)
    return f"[fact:{fid}] ({etype}, {importance}) {text}"


def _truncation_marker(dropped_minor: int, dropped_normal: int) -> str:
    total = dropped_minor + dropped_normal
    if total == 0:
        # critical-only overflow: nothing was droppable and nothing was omitted
        # — an honest notice, not a contradictory "0 facts omitted".
        return "[canon over budget: all facts are critical, none omitted]"
    return (f"[canon truncated: {total} facts omitted "
            f"({dropped_minor} minor, {dropped_normal} normal)]")


def _flag_canon_overflow(project_id: str) -> None:
    """Record that the canon block overflowed its budget for this project.
    Best-effort telemetry: matches the project by ObjectId (falling back to a
    raw string _id) and only updates an existing doc. MUST NEVER raise — a
    failed advisory write must not fail the render (and with it the AI job)."""
    try:
        filt: Dict[str, Any] = {"_id": ObjectId(project_id)}
    except (InvalidId, TypeError):
        filt = {"_id": project_id}
    try:
        db.db.projects.update_one(filt, {"$set": {"canon_overflow": True}})
    except Exception:
        logger.warning(
            "failed to set canon_overflow on project %s (telemetry only; "
            "render unaffected)", project_id, exc_info=True,
        )


def _truncate_block(project_id: str, docs: List[dict], char_budget: int) -> str:
    """Deterministic over-budget truncation. Drop ``minor`` facts first, then
    ``normal``, NEVER ``critical``; within an importance class drop from the END
    of the sorted order so the retained set is stable across calls. The marker
    is always rendered here (we only get here on overflow), even if nothing is
    droppable (critical-only overflow keeps all critical anyway)."""
    minors = [d for d in docs if d.get("importance") == Importance.MINOR.value]
    normals = [d for d in docs if d.get("importance") == Importance.NORMAL.value]
    # drop order: minor (last-first), then normal (last-first)
    drop_seq = list(reversed(minors)) + list(reversed(normals))
    dropped: set = set()

    def build() -> tuple:
        retained = [d for d in docs if d["id"] not in dropped]
        dm = sum(1 for d in minors if d["id"] in dropped)
        dn = sum(1 for d in normals if d["id"] in dropped)
        lines = [_render_line(d) for d in retained]
        lines.append(_truncation_marker(dm, dn))
        return "\n".join(lines), dm, dn

    block, dm, dn = build()
    i = 0
    while len(block) > char_budget and i < len(drop_seq):
        dropped.add(drop_seq[i]["id"])
        i += 1
        block, dm, dn = build()

    logger.warning(
        "canon block over budget for project %s: dropped %d minor, %d normal "
        "(%d chars, budget %d)", project_id, dm, dn, len(block), char_budget,
    )
    _flag_canon_overflow(project_id)
    return block


def render_canon_block(project_id: str, *, scene_ceiling: Optional[int] = None,
                       entity_slugs: Optional[Iterable[str]] = None,
                       include_global: bool = False) -> str:
    """Render the approved canon into a deterministic prompt block.

    ``entity_slugs=None`` -> whole canon (the primary path). A non-None set
    scopes the block to those entities (targeted jobs), still Mongo-only.
    ``include_global=True`` additionally folds in the project's nameless/global
    facts (``entity_slug`` None) so an entity-scoped block still carries the
    world rules / timeline events / style guardrails the continuity gate must
    check. Two consecutive calls with the same inputs return an IDENTICAL string
    (prompt-cache invariant). Over the token budget
    (:data:`settings.CANON_PROMPT_BUDGET_TOKENS`, 4 chars/token) the block is
    truncated deterministically — see :func:`_truncate_block`.
    """
    docs = _fetch_sorted_docs(project_id, scene_ceiling=scene_ceiling,
                              entity_slugs=entity_slugs,
                              include_global=include_global)
    char_budget = 4 * settings.CANON_PROMPT_BUDGET_TOKENS
    block = "\n".join(_render_line(d) for d in docs)
    if len(block) <= char_budget:
        return block
    return _truncate_block(project_id, docs, char_budget)


def render_facts_block(facts: List[CanonFact]) -> str:
    """Render an EXPLICIT list of facts into ``[fact:{id}]`` lines (GW 3.4
    crosscheck §4.2).

    Same per-line format as :func:`render_canon_block` / :func:`ask_canon` — one
    source of truth for the wire shape, so audits and citations parse identically.
    Unlike the block renderers this applies NO scene/entity query and NO budget
    truncation: the caller has already chosen the exact facts (the crosscheck's
    named-fact scope). An empty list renders to the empty string."""
    return "\n".join(_render_line(f.model_dump()) for f in facts)


def facts_for_entities(project_id: str, entity_slugs: Iterable[str],
                       scene_ceiling: Optional[int] = None) -> List[CanonFact]:
    """Entity-scoped approved facts as models, deterministically ordered
    (importance -> entity_slug -> created_at -> id). Pure Mongo query."""
    docs = _fetch_sorted_docs(project_id, scene_ceiling=scene_ceiling,
                              entity_slugs=entity_slugs)
    return [CanonFact(**d) for d in docs]


def global_facts(project_id: str,
                 scene_ceiling: Optional[int] = None) -> List[CanonFact]:
    """The project's nameless/global approved facts — those with no entity name
    (``entity_slug`` is None): world rules, timeline events, style guardrails,
    unnamed relationships. No display name matches them in a draft, so the
    continuity gate must ALWAYS check them (they were previously never scoped
    in). Deterministically ordered; pure Mongo query, scene-ceiling honored."""
    docs = _fetch_sorted_docs(project_id, scene_ceiling=scene_ceiling,
                              entity_slugs=[None])
    return [CanonFact(**d) for d in docs]


def retrieve_facts(project_id: str, query: str, *,
                   scene_ceiling: Optional[int] = None,
                   n: int = 12) -> List[CanonFact]:
    """Retrieval contract for canon facts. Under budget (the only path for now)
    this returns ALL approved facts (scene-filtered), deterministically ordered
    — callers never learn there is no search. Over budget the Chroma adapter
    (DEFERRED) would rank by ``query`` and cap at ``n``; until it lands both
    ``query`` and ``n`` are accepted and unused."""
    docs = _fetch_sorted_docs(project_id, scene_ceiling=scene_ceiling)
    return [CanonFact(**d) for d in docs]


# --- entity linking (canon-path context, plan §5, Tasks 7 & 8) ---------------
#
# These live here (not in the orchestrator) because they are pure canon-retrieval
# helpers built entirely on this module's public API — the draft paths and the
# continuity gate both consume them. The orchestrator re-exports the names so its
# existing call sites and tests are unchanged.


def entity_slugs_in_text(project_id: str, text: str) -> List[str]:
    """Approved-canon entity slugs whose display name appears (case-insensitive,
    on word boundaries — "Art" must not link inside "Martha") in ``text``.

    Deterministic — sorted, de-duplicated, a plain name match (never semantic
    ranking), so a given (canon, text) pair always yields the same slugs
    (reproducibility / prompt-cache invariant).
    """
    if not text:
        return []
    hay = text.lower()
    slugs: set = set()
    for fact in retrieve_facts(project_id, ""):
        name = fact.entity_name
        slug = fact.entity_slug
        if name and slug and re.search(rf"\b{re.escape(name.lower())}\b", hay):
            slugs.add(slug)
    return sorted(slugs)


def build_canon_context_pack(project_id: str, entity_slugs: Iterable[str]) -> Dict[str, str]:
    """Context pack v2: ``relevant_facts`` is the entity-linked slice of approved
    canon rendered as ``[fact:{id}]`` lines, byte-identical to the canon block
    (rendering delegates to :func:`render_canon_block` so the ``[fact:id]``
    contract has one source of truth). ``timeline_constraints`` /
    ``editorial_guidance`` keep the dict shape the draft prompts expect (empty on
    the canon path — that context now lives in canon facts / the hard-constraint
    block)."""
    relevant = render_canon_block(project_id, entity_slugs=list(entity_slugs))
    return {
        "relevant_facts": relevant,
        "timeline_constraints": "",
        "editorial_guidance": "",
    }


# --- ask-the-canon (Task 6) --------------------------------------------------
#
# Answer a natural-language question using ONLY approved canon facts, with
# per-sentence [fact:...] citations. Composition runs a Haiku-class model (§2:
# it only restates retrieved facts). The model is NEVER trusted to cite
# honestly — every citation is validated server-side against the facts actually
# retrieved: hallucinated ids are stripped, inline markers for stripped ids are
# removed, and an in_canon=true claim with no surviving valid citation is
# downgraded to an honest "not in canon".

# Honest answer when the canon cannot back a claim (zero facts, or an
# uncitable in_canon claim downgraded).
_NOT_IN_CANON_ANSWER = "That is not established in canon."

_ASK_SYSTEM = (
    "You are a canon librarian. Answer strictly from the supplied canon facts, "
    "cite the fact ids you use, and never introduce information the facts do "
    "not state. If the facts cannot answer, say so plainly."
)

# One [fact:<id>] marker; leading whitespace captured so stripping an invalid
# marker doesn't leave a double space.
_FACT_MARKER = re.compile(r"\s*\[fact:([^\]]+)\]")

# A cited fact id as models actually render it: "fact:<id>" or "[fact:<id>]".
_FACT_ID_RE = re.compile(r"fact:([^\]\s]+)")


def normalize_fact_id(raw: object) -> Optional[str]:
    """Normalize a model-cited fact id to the BARE stored id.

    The prompts render ids as ``[fact:abc123]``, so models routinely echo
    ``"fact:<id>"`` / ``"[fact:<id>]"`` strings where a bare id is expected
    (live Phase-3 evidence: without this, every valid citation failed the
    membership check and correct answers were downgraded to "not in canon").
    Non-strings -> ``None``; a ``fact:`` form yields the captured id; anything
    else is returned stripped (empty -> ``None``). This is THE shared
    normalizer for every server-side citation check — the continuity gate
    reuses it."""
    if not isinstance(raw, str):
        return None
    m = _FACT_ID_RE.search(raw)
    return m.group(1) if m else raw.strip() or None


def _strip_invalid_markers(answer: str, valid_ids: set) -> str:
    """Remove inline ``[fact:id]`` markers whose id is not an approved fact id
    (so the answer never shows a citation the chips can't resolve). Valid
    markers are kept verbatim; leftover runs of spaces are collapsed."""
    def repl(match: "re.Match") -> str:
        return match.group(0) if match.group(1) in valid_ids else ""

    cleaned = _FACT_MARKER.sub(repl, answer)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def ask_canon(project_id: str, question: str, *,
              scene_ceiling: Optional[int] = None) -> CanonAnswer:
    """Answer ``question`` from approved canon, with validated citations.

    Zero approved (scene-filtered) facts short-circuits WITHOUT any provider
    call — a question the canon can't possibly answer must never bill. Otherwise
    the facts render (same ``[fact:{id}]`` line format as the canon block, so
    audits and citations share one format) into a Haiku-class call, whose strict
    JSON is parsed (fences tolerated; malformed -> raise, matching extraction)
    and then validated server-side before returning a :class:`CanonAnswer`.
    """
    from app.services.claude_cli_provider import ClaudeCliProvider
    from app.services.prompts import ask_canon_prompt

    facts = retrieve_facts(project_id, question, scene_ceiling=scene_ceiling)
    if not facts:
        # No canon to draw on — honest, and crucially not billed.
        return CanonAnswer(
            answer=_NOT_IN_CANON_ANSWER, cited_fact_ids=[], in_canon=False,
        )

    valid_ids = {f.id for f in facts}
    fact_lines = "\n".join(_render_line(f.model_dump()) for f in facts)

    provider = get_provider(model="haiku", effort="low")
    resp = provider.chat(
        prompt=ask_canon_prompt(question, fact_lines),
        system_prompt=_ASK_SYSTEM,
        workflow="canon.ask",
        project_id=project_id,
        allowed_tools=[],
        max_turns=1,
    )
    if getattr(resp, "is_error", False):
        raise RuntimeError(
            f"ask-canon provider error: {(resp.content or '')[:200]}"
        )

    data = ClaudeCliProvider.extract_json(resp.content)  # raises ValueError on garbage
    answer = data.get("answer")
    if not isinstance(answer, str):
        raise ValueError("ask-canon: response missing string 'answer'")

    raw_cited = data.get("cited_fact_ids", [])
    if not isinstance(raw_cited, list):
        raw_cited = []
    in_canon = bool(data.get("in_canon", False))

    # Server-side citation validation: normalize each cited id (models echo
    # the prompt's "[fact:<id>]" rendering as "fact:<id>" strings — the bare
    # id is the stored form), then keep only ids that are real approved facts
    # from THIS retrieval, de-duped in the model's order.
    cited: List[str] = []
    seen: set = set()
    for raw_id in raw_cited:
        cid = normalize_fact_id(raw_id)
        if cid is not None and cid in valid_ids and cid not in seen:
            seen.add(cid)
            cited.append(cid)

    # Strip inline markers that point at ids we couldn't validate.
    answer = _strip_invalid_markers(answer, valid_ids)

    # A model may cite correctly INLINE ([fact:<id>]) while returning an empty
    # ``cited_fact_ids`` array. Harvest the ids from the valid markers that
    # survived stripping (union with the JSON-array ids, model order preserved,
    # de-duped) so an accurate inline-only answer isn't wrongly downgraded.
    for m in _FACT_MARKER.finditer(answer):
        cid = normalize_fact_id(m.group(1))
        if cid is not None and cid in valid_ids and cid not in seen:
            seen.add(cid)
            cited.append(cid)

    # DM2: ask-canon is informational — it DELIVERS an answer, never "decides".
    # Resolve its ledger row to ``accepted`` inline (it is not a persisted table
    # turn, so this is its ONLY outcome path — never dismissable, Binding 3/5).
    # Fires ONLY on the successful-delivery paths below, after ALL parsing and
    # validation succeed — a malformed response or provider error (which raise
    # above) must never mark the ledger "accepted" for a delivery that never
    # actually happened. The zero-facts short-circuit at the top of this
    # function never calls the provider at all, so it never reaches here.
    entry_id = getattr(resp, "ledger_entry_id", None)

    # A canon claim we can't cite is not a canon claim — downgrade honestly.
    # This is still a genuine delivery (an honest "not in canon" answer), so it
    # resolves too.
    if in_canon and not cited:
        ledger.resolve_informational(entry_id, "accepted")
        return CanonAnswer(
            answer=_NOT_IN_CANON_ANSWER, cited_fact_ids=[], in_canon=False,
        )

    ledger.resolve_informational(entry_id, "accepted")
    return CanonAnswer(answer=answer, cited_fact_ids=cited, in_canon=in_canon)
