"""Voice anchor persistence (Phase 5, Task V1 — voice-studio plan §2).

Queue-gated CRUD over the ``voice_anchors`` collection, mirroring canon's
fact lifecycle (Phase 3 ``canon_service``):

- **MANUAL** anchors (writer-pasted prose) are created ``approved`` — the text
  is the writer's own, so there is nothing to gate; only the one-line ``digest``
  is model-derived, and a failed/empty digest is non-fatal (the anchor still
  lands live). The §2.1 asymmetry argument: the queue exists to stop
  AI-originated content entering a trusted store unreviewed, and a manual anchor
  is the writer's own paste.
- **SYSTEM** anchors (:func:`propose_anchors`, the ``voice.propose`` job target)
  are created ``proposed`` from recent draft prose and must pass the Voice-rail
  queue before they inject: approve/reject only from ``proposed``; retire only
  from ``approved``. Nothing auto-approves.
- Only ``approved`` anchors are returned by :func:`approved_anchors` — the single
  helper the review pipeline calls to inject exemplars.

Sync PyMongo throughout — every handler is a plain ``def``. Decisions are
CONDITIONAL transitions (the filter includes the required source status); a
transition that does not apply returns ``None`` (the router maps that to 409).

Model routing (§2.5): both the digest and propose calls resolve their model
per-dispatch through ``model_routing_service.get_route`` (Task V4). ``voice.digest``
defaults to haiku/high (unchanged from V1); ``voice.propose`` defaults to
sonnet/high — the deliberate §2.5 convergence (propose earns the stronger default
because it makes AI judgment about which span sounds like the writer).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.database import db
from app.models.voice import AnchorSource, AnchorStatus, VoiceAnchor
from app.prompts.voice_prompts import (
    DIGEST_SYSTEM,
    PROPOSE_SYSTEM,
    build_digest_prompt,
    build_propose_prompt,
)
from app.services import document_service, ledger, model_routing_service
from app.services.claude_cli_provider import ClaudeCliProvider
from app.services.provider_factory import get_provider

logger = logging.getLogger(__name__)

COLLECTION = "voice_anchors"

_NO_OBJECTID = {"_id": 0}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _coll():
    return db.db[COLLECTION]


def get_anchor(anchor_id: str, project_id: Optional[str] = None) -> Optional[dict]:
    """Fetch one anchor by id. When ``project_id`` is given the lookup is SCOPED
    to that project — an anchor belonging to a different project reads as missing
    (``None``), so a decision routed through the wrong project's URL cannot see,
    let alone transition, a foreign anchor (N3). ``project_id=None`` is the
    unscoped/global lookup used by internal callers/tests."""
    query = {"id": anchor_id}
    if project_id is not None:
        query["project_id"] = project_id
    return _coll().find_one(query, _NO_OBJECTID)


def _next_order(project_id: str) -> int:
    """Append position: max existing order + 1 (0 for the first anchor)."""
    latest = _coll().find_one({"project_id": project_id}, sort=[("order", -1)])
    if latest is None:
        return 0
    return int(latest.get("order", -1)) + 1


def _next_approved_order(project_id: str) -> int:
    """Append position among the APPROVED anchors only (0 if none approved yet).

    Approve-time ordering: a proposed anchor was assigned an ``order`` at propose
    time against the whole-project max, which can collide with the approved
    ordering the writer actually sees. Landing a newly-approved anchor at the end
    of the *approved* list (V1 reviewer advisory) makes append-on-approval the
    single ordering rule and removes that duplicate-order collision."""
    latest = _coll().find_one(
        {"project_id": project_id, "status": AnchorStatus.APPROVED.value},
        sort=[("order", -1)],
    )
    if latest is None:
        return 0
    return int(latest.get("order", -1)) + 1


def _insert(anchor: VoiceAnchor) -> dict:
    _coll().insert_one(anchor.model_dump())
    return get_anchor(anchor.id)


# --- digest (cheap, best-effort) --------------------------------------------


def _generate_digest(project_id: str, text: str) -> tuple[str, Optional[str]]:
    """One-line style digest of a writer's exemplar. Best-effort: any failure
    (transport error, error response, unparseable JSON) yields an empty digest —
    the anchor is created regardless (§2.5). Returns ``(digest, ledger_entry_id)``.

    Routed per-dispatch via ``get_route("voice.digest")`` (default haiku with
    no effort — haiku is not effort-capable, so it always carries
    ``effort=None``; the Studio panel can retune it, Phase 5 V4).
    """
    try:
        model, effort = model_routing_service.get_route("voice.digest")
        provider = get_provider(model=model, effort=effort)
        resp = provider.chat(
            prompt=build_digest_prompt(text),
            system_prompt=DIGEST_SYSTEM,
            workflow="voice.digest",
            project_id=project_id,
            allowed_tools=[],
            max_turns=1,
        )
        ledger_id = getattr(resp, "ledger_entry_id", None)
        if getattr(resp, "is_error", False):
            return "", ledger_id
        data = ClaudeCliProvider.extract_json(resp.content)
        digest = data.get("digest")
        if isinstance(digest, str) and digest.strip():
            return digest.strip(), ledger_id
        return "", ledger_id
    except Exception:
        logger.warning(
            "voice digest generation failed for project %s (non-fatal; the "
            "anchor is created with an empty digest)", project_id, exc_info=True,
        )
        return "", None


# --- create -----------------------------------------------------------------


def add_manual_anchor(project_id: str, text: str) -> dict:
    """Add a writer-pasted anchor: created ``approved`` (writer-owned text),
    then a best-effort ``voice.digest`` call fills the one-line style digest.
    A digest failure never fails the add — the anchor stands with ``digest=""``.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("voice anchor text must be non-empty")

    anchor = VoiceAnchor(
        project_id=project_id,
        text=text,
        source=AnchorSource.MANUAL,
        status=AnchorStatus.APPROVED,
        order=_next_order(project_id),
    )
    _insert(anchor)

    digest, ledger_id = _generate_digest(project_id, text)
    if digest or ledger_id:
        _coll().update_one(
            {"id": anchor.id},
            {"$set": {"digest": digest, "ledger_entry_id": ledger_id,
                      "updated_at": _now()}},
        )
    return get_anchor(anchor.id)


def _normalize_ws(s: str) -> str:
    return " ".join(s.split())


def _quote_matches(quote: str, source_text: str) -> bool:
    """True iff ``quote`` appears in ``source_text``. Exact substring first,
    then a whitespace-collapsed containment so reflowed spacing/newlines don't
    falsely flag an otherwise-verbatim quote (canon_extraction idiom). An empty
    quote never matches."""
    if not quote or not source_text:
        return False
    if quote in source_text:
        return True
    return _normalize_ws(quote) in _normalize_ws(source_text)


# Block origins that are AI-authored and must NEVER feed the voice store:
# ai_edit (an applied span fix), ai_draft (an accepted continuation/expand),
# and the legacy "ai" value (coerces to ai_draft elsewhere).
_AI_BLOCK_ORIGINS = {"ai_edit", "ai_draft", "ai"}


def _recent_source_text(project_id: str) -> tuple[str, Optional[int]]:
    """The manuscript prose to propose exemplars from, plus its version number
    (provenance for a proposed anchor's ``source_version``).

    **Writer prose ONLY (P3 review, Group B).** Anchors exemplify the writer's
    voice; a freshly accepted proposal/continuation is AI prose carrying
    ``origin=ai_edit/ai_draft`` until the writer claims it by editing. Feeding
    the whole manuscript would let that AI prose be proposed — and verbatim-
    VERIFY — as the writer's own voice. Blocks with an AI origin are therefore
    excluded from both the prompt source and the verification corpus; a missing
    origin counts as writer (legacy rows predate provenance)."""
    manuscript = document_service.get_or_create_manuscript(project_id)
    blocks = manuscript.get("blocks", []) if manuscript else []
    prose = "\n\n".join(
        (b.get("text") or "").strip()
        for b in blocks
        if (b.get("text") or "").strip()
        and (b.get("origin") or "writer") not in _AI_BLOCK_ORIGINS
    )
    version = manuscript.get("version_count") if manuscript else None
    return prose, version


def propose_anchors(ctx, project_id: str) -> List[dict]:
    """``voice.propose`` job target: ask the model for 1-3 verbatim voice
    exemplars from recent draft prose, writing each ``source=proposed,
    status=proposed`` with provenance (``source_version``/``source_quote``/
    ``ledger_entry_id``). Nothing injects yet — the writer decides in the queue.

    Raises on a provider error or unparseable response (a silent empty return
    would be indistinguishable from "no exemplars" and hide breakage). Individual
    malformed candidates are skipped-and-logged, never fatal to the batch.

    **Provenance is verified, never trusted:** each candidate's ``text`` must be
    a genuine (whitespace-tolerant) substring of the manuscript prose — the
    prompt promises verbatim quotes, and a paraphrase entering the queue would
    present AI-authored text as the writer's own, which is exactly what the
    queue exists to prevent. Non-matching candidates are skipped-and-logged
    (an unverifiable exemplar has no value in a voice store — drop, don't flag).

    **Zero-bill guard:** an empty/whitespace manuscript returns ``[]`` before
    any provider call — there is nothing to propose from, so nothing bills.

    Routed per-dispatch via ``get_route("voice.propose")``. NOTE: propose's
    default is **sonnet/high**, which CHANGES the model from V1's hardcoded haiku
    — the deliberate §2.5 convergence (a proposal makes AI judgment about which
    span represents the writer's voice, so it earns the stronger default; digest
    stays cheap on haiku).
    """
    source_text, version = _recent_source_text(project_id)
    if not source_text.strip():
        return []

    model, effort = model_routing_service.get_route("voice.propose")
    provider = get_provider(model=model, effort=effort)
    resp = provider.chat(
        prompt=build_propose_prompt(source_text),
        system_prompt=PROPOSE_SYSTEM,
        workflow="voice.propose",
        project_id=project_id,
        job_id=getattr(ctx, "job_id", None),
        allowed_tools=[],
        max_turns=1,
    )
    if getattr(resp, "is_error", False):
        raise RuntimeError(
            f"voice propose provider error: {(resp.content or '')[:200]}"
        )

    ledger_entry_id = getattr(resp, "ledger_entry_id", None)
    data = ClaudeCliProvider.extract_json(resp.content)  # raises on garbage
    raw = data.get("anchors")
    if not isinstance(raw, list):
        raise ValueError("voice propose: response 'anchors' is not a list")

    proposed: List[dict] = []
    order = _next_order(project_id)
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            logger.warning("voice propose skipped candidate without text: %r", item)
            continue
        text = text.strip()
        if not _quote_matches(text, source_text):
            logger.warning(
                "voice propose skipped candidate not verbatim in the "
                "manuscript (model paraphrased): %r", text[:120],
            )
            continue
        digest = item.get("digest")
        digest = digest.strip() if isinstance(digest, str) else ""
        anchor = VoiceAnchor(
            project_id=project_id,
            text=text,
            digest=digest,
            source=AnchorSource.PROPOSED,
            status=AnchorStatus.PROPOSED,
            order=order,
            source_version=version,
            source_quote=text,
            ledger_entry_id=ledger_entry_id,
        )
        _insert(anchor)
        order += 1
        proposed.append(get_anchor(anchor.id))
    return proposed


# --- decisions (conditional transitions; None == refused) -------------------


def _transition(anchor_id: str, from_status: AnchorStatus,
                fields: Dict[str, Any],
                project_id: Optional[str] = None) -> Optional[dict]:
    """Atomically move an anchor out of ``from_status``. ``None`` if the anchor
    is missing or not in that status (race-free: the status check and the write
    are one ``update_one``). When ``project_id`` is given it is part of the match
    filter, so a foreign-project anchor never matches (N3 scoping)."""
    query = {"id": anchor_id, "status": from_status.value}
    if project_id is not None:
        query["project_id"] = project_id
    result = _coll().update_one(query, {"$set": fields})
    if result.matched_count == 0:
        return None
    return get_anchor(anchor_id)


def _record_decision(anchor: dict, action: str,
                     reason: Optional[str] = None) -> None:
    """Append an approve/reject outcome event to the anchor's proposal ledger
    entry (Phase-3 idiom). Anchors without a ``ledger_entry_id`` are a silent
    no-op. Best-effort: a ledger failure MUST NEVER fail the decision."""
    entry_id = anchor.get("ledger_entry_id")
    if not entry_id:
        return
    event: Dict[str, Any] = {"anchor_id": anchor["id"], "action": action}
    if reason:
        event["reason"] = reason
    try:
        ledger.set_outcome(entry_id, event)
    except Exception:
        logger.warning(
            "failed to record voice %s outcome on ledger entry %s (telemetry "
            "only; the decision stands)", action, entry_id, exc_info=True,
        )


def approve_anchor(anchor_id: str, project_id: Optional[str] = None) -> Optional[dict]:
    """Approve a PROPOSED anchor; it becomes eligible for injection and lands at
    the END of the approved ordering (append-on-approval — V1 advisory). ``None``
    if refused (missing / not proposed / foreign project when ``project_id`` is
    given — N3 scoping)."""
    current = get_anchor(anchor_id, project_id)
    if current is None:
        return None
    approved = _transition(anchor_id, AnchorStatus.PROPOSED, {
        "status": AnchorStatus.APPROVED.value,
        "order": _next_approved_order(current["project_id"]),
        "updated_at": _now(),
    }, project_id=project_id)
    if approved is not None:
        _record_decision(approved, "accepted")
    return approved


def reject_anchor(anchor_id: str, reason: Optional[str] = None,
                  project_id: Optional[str] = None) -> Optional[dict]:
    """Reject a PROPOSED anchor; kept for audit, never injected. ``None`` if
    refused (incl. a foreign project when ``project_id`` is given — N3 scoping).
    An optional ``reason`` is persisted as ``rejection_reason``."""
    fields: Dict[str, Any] = {
        "status": AnchorStatus.REJECTED.value, "updated_at": _now(),
    }
    if reason:
        fields["rejection_reason"] = reason
    rejected = _transition(anchor_id, AnchorStatus.PROPOSED, fields,
                           project_id=project_id)
    if rejected is not None:
        _record_decision(rejected, "rejected", reason)
    return rejected


def retire_anchor(anchor_id: str, project_id: Optional[str] = None) -> Optional[dict]:
    """Retire an APPROVED anchor; it stops injecting immediately. ``None`` if
    refused (missing / not approved / foreign project when ``project_id`` is
    given — N3 scoping)."""
    return _transition(anchor_id, AnchorStatus.APPROVED, {
        "status": AnchorStatus.RETIRED.value, "updated_at": _now(),
    }, project_id=project_id)


# --- edits ------------------------------------------------------------------


def edit_digest(anchor_id: str, digest: str,
                project_id: Optional[str] = None) -> Optional[dict]:
    """Overwrite an anchor's one-line style digest (writer-editable copy). When
    ``project_id`` is given the update is scoped to it, so a foreign-project
    anchor is never edited (N3 scoping)."""
    query = {"id": anchor_id}
    if project_id is not None:
        query["project_id"] = project_id
    _coll().update_one(
        query,
        {"$set": {"digest": (digest or "").strip(), "updated_at": _now()}},
    )
    return get_anchor(anchor_id, project_id)


def reorder(project_id: str, ordered_ids: List[str]) -> Optional[List[dict]]:
    """Reorder the APPROVED anchors to match ``ordered_ids`` (0-based ``order``
    reassigned). Returns the reordered approved list, or ``None`` if refused.

    Refuses (returns None, router 409) on any id-set mismatch against the
    project's APPROVED anchor ids — a missing, extra, unknown, or non-approved
    id means the client's view is stale, and applying it would silently corrupt
    the ordering (concept_service.reorder_beats idiom). Reorder is a rail
    affordance over the approved surface (``approved_anchors`` is the ordered
    list the writer sees), so only approved anchors are compared and renumbered;
    proposed/rejected/retired anchors are untouched.

    Concurrency: last-write-wins on concurrent reorders (accepted under
    single-user LOCAL_MODE — the whole sequence is reapplied by whoever saves
    last, never a partial interleave of indexes from two views that both passed
    the id-set check).
    """
    approved = approved_anchors(project_id)
    approved_ids = {a["id"] for a in approved}
    if set(ordered_ids) != approved_ids or len(ordered_ids) != len(approved):
        return None
    for i, aid in enumerate(ordered_ids):
        _coll().update_one(
            {"id": aid, "project_id": project_id},
            {"$set": {"order": i, "updated_at": _now()}},
        )
    return approved_anchors(project_id)


# --- reads ------------------------------------------------------------------


def list_anchors(project_id: str,
                 status: Optional[AnchorStatus] = None) -> List[dict]:
    """Anchors for a project, ordered by ``order`` then creation. ``status``
    filters to one lifecycle state; ``None`` returns every anchor."""
    q: Dict[str, Any] = {"project_id": project_id}
    if status is not None:
        q["status"] = status.value if isinstance(status, AnchorStatus) else status
    return list(_coll().find(q, _NO_OBJECTID).sort([("order", 1), ("created_at", 1)]))


def approved_anchors(project_id: str) -> List[dict]:
    """The injection filter: only ``approved`` anchors ever reach a prompt or a
    disclosure list. One shared helper feeds both review and expand so the
    injected block is identical on both surfaces (§2.3)."""
    return list_anchors(project_id, status=AnchorStatus.APPROVED)
