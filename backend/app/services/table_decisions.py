"""Shared decision scaffolding (R3, deferred from Phase 3).

Every decideable slip follows the SAME shape: atomically claim it (``pending`` ->
a terminal state; exactly one concurrent decision wins, the loser gets nothing),
run the decision's effect (apply the span / append the blocks / persist the take
turn), record the ledger outcome on success, and roll the claim back if the
effect raises. This module extracts that spine so a new decideable kind — the
Phase-4 ``riff_pitch`` (Task 8) — is a registry entry plus an effect callback,
not a re-implementation of the claim/rollback/outcome dance.

Service layer only: NO HTTP. The claim primitives live in ``table_service``; the
router translates :class:`AlreadyDecided` (and any effect exception) into its
status codes.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from app.services import ledger, table_service

logger = logging.getLogger(__name__)


class AlreadyDecided(Exception):
    """The atomic claim found nothing to claim — a concurrent decision already
    won, or the slip was never in a claimable state. The router turns this into a
    409 (with the authoritative state read separately for the client)."""


@dataclass(frozen=True)
class _Decision:
    """One registered decision: how to claim it, how to undo the claim if the
    effect fails, and the ledger outcome action a success records."""

    claim: Callable[[str, int, Optional[dict]], Optional[dict]]
    rollback: Callable[[str, int], None]
    outcome: str


def _reopen(project_id: str, seq: int) -> None:
    table_service.reopen_proposal(project_id, seq)


def _claim_proposal(action: str) -> Callable[[str, int, Optional[dict]], Optional[dict]]:
    """A claim callable for the proposal family (``decide_proposal`` is
    kind-agnostic across proposal / append_proposal — it matches the seq)."""

    def _do(project_id: str, seq: int, claim_extra: Optional[dict]) -> Optional[dict]:
        return table_service.decide_proposal(
            project_id, seq, action, set_extra=claim_extra)

    return _do


def _claim_pitch(target_state: str) -> Callable[[str, int, Optional[dict]], Optional[dict]]:
    """A claim callable for a ``riff_pitch`` (pending → target_state)."""

    def _do(project_id: str, seq: int, claim_extra: Optional[dict]) -> Optional[dict]:
        return table_service.claim_pitch(
            project_id, seq, target_state, set_extra=claim_extra)

    return _do


def _reopen_pitch(project_id: str, seq: int) -> None:
    """Roll a just-claimed pitch back after a take/decline effect failed —
    SEGMENT-AWARE (C4). If a steer superseded this segment in the meantime (a
    sibling pitch is already ``superseded``, or the root has advanced to a later
    segment), reopen to ``superseded`` so the pitch rejoins its dead siblings
    instead of stranding PENDING in a segment nothing will ever settle. Otherwise
    reopen to ``pending`` as before. Best-effort re-settle so the shared ledger
    row self-corrects (D3's replace_outcome makes this idempotent)."""
    pitch = table_service.get_turn(project_id, seq)
    payload = (pitch or {}).get("payload") or {}
    root_seq, segment = payload.get("reply_to"), payload.get("segment")
    target = "pending"
    if root_seq is not None and segment is not None:
        try:
            root_seq, segment = int(root_seq), int(segment)
            siblings = table_service.find_riff_pitches(project_id, root_seq, segment)
            steered = any(
                (p.get("payload") or {}).get("state") == "superseded"
                for p in siblings if p.get("seq") != seq
            ) or table_service.last_riff_segment(project_id, root_seq) > segment
            if steered:
                target = "superseded"
        except Exception:  # any read hiccup — fall back to the safe pending reopen
            target = "pending"
    table_service.claim_pitch(project_id, seq, target,
                              expected=("taken", "declined"))
    if root_seq is not None and segment is not None:
        try:
            table_service.settle_pitch_ledger_outcome(
                project_id, int(root_seq), int(segment))
        except Exception:
            logger.warning("pitch reopen re-settle failed (non-fatal)", exc_info=True)


# (kind, action) -> how to run that decision. proposal and append_proposal share
# the same claim/rollback primitives (both decideable, matched by seq); riff_pitch
# registers here in Task 8.
DECISIONS: dict[tuple[str, str], _Decision] = {
    ("proposal", "accept"): _Decision(_claim_proposal("accept"), _reopen, "accepted"),
    ("proposal", "decline"): _Decision(_claim_proposal("decline"), _reopen, "dismissed"),
    ("append_proposal", "accept"): _Decision(_claim_proposal("accept"), _reopen, "accepted"),
    ("append_proposal", "decline"): _Decision(_claim_proposal("decline"), _reopen, "dismissed"),
    # Phase 4 pitch decisions. The per-pitch claim is generic; the LEDGER outcome
    # is NOT — all pitches share one row, so the sticky rule (Binding 4) is applied
    # by the router via table_service.settle_pitch_ledger_outcome with
    # record_outcome=False (the ``outcome`` here is informational only).
    ("riff_pitch", "take"): _Decision(_claim_pitch("taken"), _reopen_pitch, "accepted"),
    ("riff_pitch", "decline"): _Decision(_claim_pitch("declined"), _reopen_pitch, "dismissed"),
}


def decide(
    project_id: str,
    seq: int,
    kind: str,
    action: str,
    effect_fn: Callable[[dict], object],
    *,
    ledger_entry_id: Optional[str] = None,
    claim_extra: Optional[dict] = None,
    outcome_extra: Optional[dict] = None,
    on_error: Optional[Callable[[str, int, BaseException], None]] = None,
    record_outcome: bool = True,
) -> dict:
    """Run one decision through the shared claim -> effect -> outcome scaffolding.

    1. **Claim** the slip atomically (``pending`` -> the action's terminal state).
       Nothing to claim -> :class:`AlreadyDecided`.
    2. Run ``effect_fn(claimed)`` — ``claimed`` is the AFTER-image of the claim
       (the endpoint responds with it; no trailing re-fetch). If it raises, the
       claim is rolled back (``on_error`` if given — it owns the rollback and
       receives the exception, e.g. span-accept's stale-aware reopen; otherwise
       the registered ``rollback``) and the exception re-raised.
    3. On success, record the ledger outcome (unless ``record_outcome`` is False —
       the sticky shared-row pitch rule in Task 8 records it itself).

    Returns the claimed (after-image) turn. ``claim_extra`` merges extra ``$set``
    fields into the claim (e.g. the pre-computed ``applied_span``); ``outcome_extra``
    merges extra keys into the recorded outcome.
    """
    descriptor = DECISIONS.get((kind, action))
    if descriptor is None:
        raise ValueError(f"no decision registered for {(kind, action)!r}")

    claimed = descriptor.claim(project_id, seq, claim_extra)
    if claimed is None:
        raise AlreadyDecided(f"{kind} at seq {seq} was already decided")

    try:
        effect_fn(claimed)
    except BaseException as exc:  # noqa: BLE001 — rollback then re-raise everything
        try:
            if on_error is not None:
                on_error(project_id, seq, exc)
            else:
                descriptor.rollback(project_id, seq)
        except Exception:
            logger.error("decision rollback failed for %s seq %s (non-fatal)",
                         kind, seq, exc_info=True)
        raise

    if record_outcome:
        outcome = {"action": descriptor.outcome, "proposal_seq": seq}
        if outcome_extra:
            outcome.update(outcome_extra)
        ledger.set_outcome(ledger_entry_id, outcome)

    return claimed
