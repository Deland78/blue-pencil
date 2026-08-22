"""Model routing service (Phase 5, Task V4 — FDD §5, §2.10; plan §4).

Model routing is DATA-in-Mongo, not hardcoded call-site strings. A single global
``model_routes`` doc (``_id="__default__"``) holds writer overrides;
:data:`DEFAULT_MODEL_ROUTES` is the ONE source of code defaults.

``get_route(workflow)`` is consulted at EVERY dispatch (per-dispatch, uncached —
DM3's "for that pass only" is real only if the next review re-reads the route at
the moment it dispatches a pass). Overrides store the provider ALIAS
(``opus``/``sonnet``/``haiku``) that ``get_provider`` already takes, never a raw
``claude-*`` id — the ledger records whatever concrete id the provider resolves,
which is what DM3 reads.

:data:`MANAGED_WORKFLOWS` are NOT routable (plan §4 decision (b)): the continuity
gate runs a haiku-low → sonnet-high ESCALATION and hardcodes sonnet-high repair;
canon extraction hardcodes sonnet-high. Those are policies, not single-model
routes — the Studio Models panel shows them as read-only "managed" rows.
``set_route`` refuses a managed OR unknown workflow (returns ``None``; the router
maps that to 422 at V5).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, Mapping, Optional, Tuple

from app.core.config import settings
from app.core.database import db

logger = logging.getLogger(__name__)

COLLECTION = "model_routes"
_DOC_ID = "__default__"

# Workflow ids carry dots ("review.comments"), and Mongo reads a dotted $set /
# $unset key as a NESTED PATH — so a targeted `overrides.review.comments` write
# would corrupt the doc into {overrides:{review:{comments:...}}}. We store each
# override under a DOT-SAFE key (the dot swapped for a sentinel that is a legal
# field-name char and never appears in a workflow id — ids are [a-z.]), and
# decode on read. A raw dotted key from any pre-encoding doc carries no sentinel,
# so `_decode_wf` passes it through unchanged (backward-compatible reads).
_DOT_SENTINEL = ":"


def _encode_wf(workflow: str) -> str:
    return workflow.replace(".", _DOT_SENTINEL)


def _decode_wf(stored_key: str) -> str:
    return stored_key.replace(_DOT_SENTINEL, ".")


def _normalize_effort(model: str, effort: Optional[str]) -> Optional[str]:
    """Store-time normalization: a FALSY effort (``None``/``""``) on an
    effort-capable alias (opus/sonnet/fable — ``_EFFORT_ALIASES``) is filled
    with ``"high"`` so an omitted-effort PUT doesn't silently clear the
    intended default down to ``None`` (which would run the SDK at its own
    default and break the Models panel's effort ``<select>``). haiku is left
    untouched — it is not effort-capable and always carries ``effort=None``.
    Purely a store-time concern: ``route_is_valid`` must keep treating
    ``effort=None`` as a VALID INPUT (a haiku route legitimately has none)."""
    if model in _EFFORT_ALIASES and not effort:
        return "high"
    return effort

# The finite set of storable provider aliases (§1.3). get_provider resolves each
# to the concrete SDK_MODEL_* id; the panel's dropdown offers only these. Phase 5
# adds ``fable`` (wired end-to-end — Binding 8).
_VALID_ALIASES = ("opus", "sonnet", "haiku", "fable")

# Effort is model-gated (Binding 7): a route may carry an effort ONLY when its
# alias is one of these (NOT haiku). Gate on this explicit set — never on the
# provider's ``_resolve_model`` (a no-arg instance method, uncallable with an
# alias). ``xhigh`` joins the valid efforts in Phase 5.
_VALID_EFFORTS = {"low", "medium", "high", "xhigh"}
_EFFORT_ALIASES = {"opus", "sonnet", "fable"}

# Unknown-workflow fallback: a safe middle route, but LOGGED so a typo'd dispatch
# site surfaces instead of being silently mis-routed forever.
_UNKNOWN_FALLBACK: Tuple[str, str] = ("sonnet", "high")

# The single source of code defaults. Every EDITABLE workflow lives here; a
# workflow absent from an override falls back to its entry here. Effort is
# Optional — a haiku route carries ``None`` (Binding 7).
DEFAULT_MODEL_ROUTES: Dict[str, Tuple[str, Optional[str]]] = {
    # review (Phase 2)
    "review.letter":    ("opus",   "high"),
    "review.comments":  ("sonnet", "high"),
    "review.fix":       ("sonnet", "high"),
    # (review.discuss removed in GW3 Phase 2 — the per-issue discuss endpoint is
    # retired; the conversation moved to the table.turn pipeline.)
    # table read (GW3 Phase 2 — the two personas at the desk; Task 9 overrides
    # these to sonnet at the gate via the Models panel, not here).
    "table.editor":     ("opus",   "high"),
    "table.writer":     ("opus",   "high"),
    # Phase 3 "The Slips": Writer diff / continue-from-here / revise generation.
    "table.proposal":   ("opus",   "high"),
    # Phase 4 "The Riff": the nested Editor↔Writer exchange + its pitches leg
    # (all opus/high, the room's precedent; instantly tunable in the Models panel).
    "table.riff.editor":  ("opus", "high"),
    "table.riff.writer":  ("opus", "high"),
    "table.riff.pitches": ("opus", "high"),
    # voice (Phase 5)
    # voice.digest defaults to haiku with NO effort — haiku carries effort=None so
    # the seeded defaults stay self-consistent with the effort gate (Binding 7).
    "voice.digest":     ("haiku",  None),
    "voice.propose":    ("sonnet", "high"),
}

# Read-only "managed" rows the panel DISPLAYS but never edits (plan §4 (b)).
# Honest descriptions of policy the gate/extraction pipeline own in-code — NOT
# routable (making them editable would be a dead control displaying a lie).
MANAGED_WORKFLOWS: Dict[str, str] = {
    "continuity.verify": "haiku-low → sonnet-high escalation, managed by the continuity gate",
    "continuity.repair": "sonnet-high, managed by the continuity gate",
    "canon.extraction":  "sonnet-high, managed by the extraction pipeline",
    # Phase 5 (Binding 6): the dismiss-reason categorizer hardcodes haiku and is
    # NOT routed through get_route — this entry is a display-only label so the
    # workflow has a human-readable row in the Models panel.
    "table.categorize":  "haiku, display-only label derived from a dismissal reason",
}


# Per-workflow display metadata for the Models panel (GW3.2 b). ADVISORY ONLY —
# the recommendation never changes routing. role is a FACT pinned by dispatch-site
# trace, not a guess. Covers EVERY routable (DEFAULT_MODEL_ROUTES) AND managed
# (MANAGED_WORKFLOWS) workflow. ``recommended_effort`` is ``None`` where the
# recommended model carries no effort (haiku).
WORKFLOW_META: Dict[str, dict] = {
    # review (Phase 2)
    "review.letter": {
        "description": "Writes the editorial letter — the big-picture read of the "
                       "whole manuscript, the highest-stakes editorial judgment.",
        "recommended_model": "opus", "recommended_effort": "high", "role": "editor",
    },
    "review.comments": {
        "description": "Writes the margin and line comments — structured, "
                       "higher-volume notes anchored to specific passages.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "editor",
    },
    "review.fix": {
        "description": "Applies an accepted fix to the manuscript, rewriting the "
                       "flagged passage as a structured edit.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "editor",
    },
    # table read (GW3 Phase 2)
    "table.editor": {
        "description": "Speaks the Editor's turn at the table — critique and "
                       "dialogue in the Table Read.",
        "recommended_model": "opus", "recommended_effort": "high", "role": "editor",
    },
    "table.writer": {
        "description": "Speaks the Writer's turn at the table — drafting and "
                       "dialogue in the Table Read.",
        "recommended_model": "opus", "recommended_effort": "high", "role": "writer",
    },
    "table.proposal": {
        "description": "Drafts a surgical, structured edit proposal — a diff the "
                       "writer can accept or reject.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "writer",
    },
    # riff (Phase 4) — exploratory, cost-sensitive bounce
    "table.riff.editor": {
        "description": "Bounces the Editor's side of a riff — a fast, exploratory, "
                       "cost-sensitive exchange.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "editor",
    },
    "table.riff.writer": {
        "description": "Bounces the Writer's side of a riff — a fast, exploratory, "
                       "cost-sensitive exchange.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "writer",
    },
    "table.riff.pitches": {
        "description": "Generates the riff's pitch list that both the Editor and "
                       "Writer voices contribute to.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "both",
    },
    # voice (Phase 5)
    "voice.digest": {
        "description": "Distills voice samples into a short mechanical digest of "
                       "the writer's style.",
        "recommended_model": "haiku", "recommended_effort": None, "role": "system",
    },
    "voice.propose": {
        "description": "Proposes candidate voice anchors mined from the "
                       "manuscript.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "system",
    },
    # managed (policy-owned, not routable)
    "continuity.verify": {
        "description": "Verifies continuity across the manuscript, escalating from "
                       "haiku to sonnet when a check needs a closer read.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "system",
    },
    "continuity.repair": {
        "description": "Repairs a flagged continuity break, rewriting the offending "
                       "passage.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "system",
    },
    "canon.extraction": {
        "description": "Extracts canon facts from newly approved text to keep the "
                       "story bible current.",
        "recommended_model": "sonnet", "recommended_effort": "high", "role": "system",
    },
    "table.categorize": {
        "description": "Categorizes a table turn mechanically — a lightweight label "
                       "derived from the turn.",
        "recommended_model": "haiku", "recommended_effort": None, "role": "system",
    },
}


# GW3.2 Component 3 (spec §4.3): per-workflow ``max_tokens`` ceilings, resolved in
# the SDK provider (which already receives ``workflow``). Unmapped workflows fall
# back to the 32K ``settings.SDK_MAX_TOKENS`` default via :func:`max_tokens_for`
# — do NOT add default-valued rows here (they'd freeze the setting at import
# time while the fallback reads it live). The CLI provider is unaffected — it
# sends no ``--max-tokens`` flag.
#
# SIZING RULE (GW3.2 review fix): ``max_tokens`` caps thinking + text TOGETHER.
# Any workflow that can run on an effort-capable model (every ROUTABLE workflow
# — the Models panel can reroute it) must leave adaptive-thinking headroom, or
# an ordinary hard prompt truncates mid-envelope (stop_reason=max_tokens),
# fails its validator, and bills a doomed retry. 16384 halves the rate-limit
# reservation vs the 32K default while staying far above observed outputs.
# Tiny ceilings are ONLY for workflows that hardcode haiku (no thinking).
MAX_TOKENS_BY_WORKFLOW: Dict[str, int] = {
    "table.categorize": 256,     # hardcoded haiku (see MANAGED_WORKFLOWS note)
    "canon.ask": 2000,           # hardcoded haiku/low (canon_service), short answers
    "voice.digest": 8192,        # ROUTABLE — needs thinking headroom off-haiku
    "table.proposal": 16384,
    "table.riff.editor": 16384,
    "table.riff.writer": 16384,
    "table.riff.pitches": 16384,
}


def max_tokens_for(workflow: Optional[str]) -> int:
    return MAX_TOKENS_BY_WORKFLOW.get(workflow, settings.SDK_MAX_TOKENS)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _coll():
    return db.db[COLLECTION]


def _overrides() -> dict:
    """The writer's per-workflow overrides (keyed by the DOTTED workflow id),
    read from the single global doc at every call — NEVER cached (DM3).

    DB-guarded like ledger.py: a disconnected (``db.db is None``) or transiently
    unreachable Mongo degrades to ``{}`` (→ code defaults) rather than raising.
    Background dispatches consult routing every turn; a DB blip must never fail a
    whole generation — a regression the infallible Phase-4 in-memory dicts
    couldn't have. Stored dot-safe keys are decoded back to the dotted id here."""
    if db.db is None:
        return {}
    try:
        doc = _coll().find_one({"_id": _DOC_ID})
    except Exception:  # transient Mongo error — degrade to code defaults
        logger.warning(
            "model_routing: overrides read failed; falling back to code defaults",
            exc_info=True,
        )
        return {}
    if not doc:
        return {}
    raw = doc.get("overrides", {}) or {}
    return {_decode_wf(k): v for k, v in raw.items()}


def get_route(workflow: str) -> Tuple[str, Optional[str]]:
    """Resolve ``(model_alias, effort)`` for a workflow at dispatch time.

    Persisted override wins; else the code default; else the unknown fallback
    ``('sonnet','high')`` WITH a warning naming the workflow. Reads the
    ``model_routes`` doc on EVERY call (per-dispatch, uncached — DM3). Never
    raises ``KeyError``. ``effort`` may be ``None`` (a haiku route, or an override
    that stored no effort — Binding 7); the provider only sends effort when it is
    truthy AND the model supports it.
    """
    ov = _overrides().get(workflow)
    if isinstance(ov, dict) and ov.get("model"):
        return ov["model"], ov.get("effort")
    if workflow in DEFAULT_MODEL_ROUTES:
        return DEFAULT_MODEL_ROUTES[workflow]
    logger.warning(
        "model_routing: unknown workflow %r has no route — falling back to %s. "
        "A dispatch-site typo would otherwise be silently mis-routed forever.",
        workflow, _UNKNOWN_FALLBACK,
    )
    return _UNKNOWN_FALLBACK


def route_is_valid(workflow: str, model: str, effort: Optional[str] = None) -> bool:
    """Dry-run predicate: ``True`` iff :func:`set_route` would persist this trio —
    a ROUTABLE (non-managed, known) workflow, an ``opus|sonnet|haiku|fable`` alias,
    and (when an effort is given) an effort that is valid AND allowed on this alias.

    Effort gating (Binding 7): an effort is valid only when it is one of
    ``low|medium|high|xhigh`` AND the alias is one of ``_EFFORT_ALIASES``
    (opus/sonnet/fable — NOT haiku). ``effort=None`` is always allowed (a haiku
    route, or an override that stores no effort). Lets a batch PUT validate EVERY
    override before persisting ANY (set_route persists eagerly). Shares set_route's
    checks so the two never drift.
    """
    if workflow in MANAGED_WORKFLOWS or workflow not in DEFAULT_MODEL_ROUTES:
        return False
    if model not in _VALID_ALIASES:
        return False
    if effort is not None:
        if effort not in _VALID_EFFORTS or model not in _EFFORT_ALIASES:
            return False
    return True


def _decoded_doc() -> Optional[dict]:
    """The persisted route doc (minus ``_id``) with ``overrides`` keys decoded
    back to their dotted workflow ids — the shape callers/tests expect."""
    doc = _coll().find_one({"_id": _DOC_ID}, {"_id": 0})
    if not doc:
        return None
    raw = doc.get("overrides")
    if isinstance(raw, dict):
        doc["overrides"] = {_decode_wf(k): v for k, v in raw.items()}
    return doc


def set_route(workflow: str, model: str,
              effort: Optional[str] = None) -> Optional[dict]:
    """Persist an override for a ROUTABLE workflow.

    Refuses (returns ``None`` — the router maps that to 422 at V5) a MANAGED or
    UNKNOWN workflow, a ``model`` outside the finite alias set, or an effort that
    is invalid on this alias (effort-on-haiku, an unknown effort — Binding 7). The
    default ``effort`` is ``None`` (no effort) so a haiku override via the 2-arg
    form is valid; opus/sonnet/fable overrides pass an explicit effort. The write
    is a TARGETED ``$set`` of the single ``overrides.<encoded-wf>`` subfield — it
    never rewrites the whole ``overrides`` object, so two overlapping
    single-workflow saves cannot clobber each other (Mongo's per-field $set is
    atomic). Returns the persisted doc.
    """
    return set_routes({workflow: (model, effort)})


def set_routes(overrides: Mapping[str, Tuple[str, Optional[str]]]) -> Optional[dict]:
    """Persist many route overrides in ONE atomic ``update_one``.

    Every entry is validated FIRST; if ANY is a managed/unknown workflow or a
    bad alias, NOTHING is written and ``None`` is returned (so a partly-invalid
    batch never half-applies). Each valid entry is a TARGETED
    ``$set`` of its own ``overrides.<encoded-wf>`` subfield, so the single write
    (a) is execution-atomic — a mid-batch DB error can't leave earlier entries
    written — and (b) touches only the batch's own workflows, leaving a
    concurrent save of a DIFFERENT workflow intact. Returns the persisted doc.

    BACKWARD-COMPAT: a pre-encoding doc (written by the old whole-dict ``$set``)
    stored a workflow id as a LITERAL dotted field ('review.comments'). A dotted
    ``$unset`` can't target such a field (Mongo reads the dot as a nested path),
    so when a batch workflow already has a raw dotted key present we fall to a
    read-rebuild-write of ``overrides`` that DROPS the raw duplicate while adding
    the encoded key — otherwise get_route would return an ambiguous stale value.
    The common path (no legacy raw key) stays a targeted, concurrency-safe write.
    """
    items = list(overrides.items())
    if any(not route_is_valid(wf, model, effort) for wf, (model, effort) in items):
        return None
    if not items:
        return _decoded_doc()
    doc = _coll().find_one({"_id": _DOC_ID})
    raw_ov = dict((doc or {}).get("overrides") or {})
    # A raw dotted key for a batch workflow is the literal id (no sentinel); its
    # presence forces the legacy rebuild since it can't be $unset by dot notation.
    legacy_hits = [wf for wf, _ in items if wf in raw_ov]
    if legacy_hits:
        # ACCEPTED RESIDUAL: this legacy branch does a whole-`overrides` $set
        # (the only way to drop a literal-dotted field a dotted $unset can't
        # reach), so a concurrent targeted save of a DIFFERENT workflow landing
        # between the read above and this write would be lost. The window is a
        # one-time, per-legacy-key migration transient — the FIRST write through
        # here migrates the raw key to encoded form, after which every save is the
        # concurrency-safe targeted path below. On the single-user local Studio
        # panel two truly-concurrent saves don't occur, so this is documented,
        # not defended with an (untestable) CAS retry.
        new_ov = dict(raw_ov)
        for wf in legacy_hits:
            new_ov.pop(wf, None)                       # drop the stale RAW duplicate
        for wf, (model, effort) in items:
            eff = _normalize_effort(model, effort)
            new_ov[_encode_wf(wf)] = {"model": model, "effort": eff}
        _coll().update_one(
            {"_id": _DOC_ID},
            {"$set": {"overrides": new_ov, "updated_at": _now()}},
            upsert=True,
        )
        return _decoded_doc()
    update: Dict[str, object] = {"updated_at": _now()}
    for wf, (model, effort) in items:
        eff = _normalize_effort(model, effort)
        update[f"overrides.{_encode_wf(wf)}"] = {"model": model, "effort": eff}
    _coll().update_one({"_id": _DOC_ID}, {"$set": update}, upsert=True)
    return _decoded_doc()


def reset_route(workflow: str) -> Optional[dict]:
    """Clear one override back to its code default. Returns the persisted doc, or
    ``None`` for an unknown workflow / no doc yet. Idempotent — a no-op when the
    workflow had no override.

    Normally a TARGETED ``$unset`` of the single ``overrides.<encoded-wf>``
    subfield, so it never rewrites (and so never clobbers a concurrent save of)
    the rest of the overrides. BACKWARD-COMPAT: if a pre-encoding RAW dotted key
    ('review.comments') is present it can't be reached by a dotted ``$unset``
    (Mongo reads the dot as a nested path), so we read-rebuild-write ``overrides``
    dropping BOTH the raw and encoded forms — otherwise the pre-fix override
    could never be cleared."""
    if workflow not in DEFAULT_MODEL_ROUTES:
        return None
    doc = _coll().find_one({"_id": _DOC_ID})
    if not doc:
        return None
    raw_ov = dict(doc.get("overrides") or {})
    if workflow in raw_ov:  # legacy RAW dotted key present — rebuild to drop it
        enc = _encode_wf(workflow)
        new_ov = {k: v for k, v in raw_ov.items() if k != workflow and k != enc}
        _coll().update_one(
            {"_id": _DOC_ID},
            {"$set": {"overrides": new_ov, "updated_at": _now()}},
        )
        return _decoded_doc()
    _coll().update_one(
        {"_id": _DOC_ID},
        {"$unset": {f"overrides.{_encode_wf(workflow)}": ""},
         "$set": {"updated_at": _now()}},
    )
    return _decoded_doc()
