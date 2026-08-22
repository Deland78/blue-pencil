"""Studio API (Phase 5, voice-studio plan §5 — DM2/DM3/DM4).

Studio is a global surface (FDD §1 places it globally, replacing legacy
Calibration). Three concerns live under ``/studio``:

* **Models** (DM3) — per-action model routing as data-in-Mongo. ``GET`` merges
  code defaults + writer overrides for every *routable* workflow and lists the
  read-only *managed* rows (continuity/extraction — not single-model routes,
  §4.1). ``PUT`` validates the workflow is routable, the alias is
  ``opus|sonnet|haiku``, and the effort is a ``low|medium|high`` enum — any
  violation ``422`` (no dead/invalid assignment). ``reset`` clears one override;
  reset of a valid workflow with no override is idempotent ``200``, never ``422``.
* **Ledger** (DM4) — filtered/paginated rows from ``ledger_entries``. The list is
  METADATA-ONLY (a full-text list would ship megabytes of prompts); the detail
  endpoint returns the complete prompt/output. ``export`` streams jsonl bounded
  at ``ts <= t0`` (snapshotted at request receipt) so a background insert can't
  break the closer's line-count == ``countDocuments`` check.
* **Rules** (DM2) — lifetime fired/dismissed counters per rule (from
  ``review_issues`` and ``ledger_entries.outcome_events`` — no new collection).

All handlers are sync ``def`` (sync PyMongo throughout).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Dict, List, Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.database import db
from app.services import ledger_annotations_service
from app.services import ledger_categories_service
from app.services import model_routing_service as mrs
from app.services import rule_stats_service

LEDGER = "ledger_entries"

# Ledger is server-side paginated (§DM4) — a client-side sort would only
# reorder the CURRENT page, not the overall filtered set ("highest cost"
# would show the top of page 1 by ts, not the true max). Sort is therefore
# applied in the Mongo query itself, via this whitelist mapping the public
# `sort_by` values to their stored field names — NEVER sort by a raw
# client-supplied field name.
_SORT_FIELDS = {"ts": "ts", "cost": "cost_usd", "input": "input_tokens",
                "output": "output_tokens"}


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])


# --- Models panel (DM3) ------------------------------------------------------


class Effort(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"


class RouteOverrideBody(BaseModel):
    model: str
    # A Pydantic enum here means a bad effort value is a 422 at request parse.
    # Optional (Phase 5, Binding 7): a haiku route carries NO effort, and effort
    # on a non-effort alias is rejected downstream by route_is_valid → 422.
    effort: Optional[Effort] = None


class PutModelsRequest(BaseModel):
    overrides: Dict[str, RouteOverrideBody]


def _models_payload() -> dict:
    """Effective route table: defaults merged with overrides for every routable
    workflow (with an ``is_override`` flag), plus the read-only managed rows."""
    overrides = mrs._overrides()
    routes: Dict[str, dict] = {}
    for workflow in mrs.DEFAULT_MODEL_ROUTES:
        model, effort = mrs.get_route(workflow)
        routes[workflow] = {
            "model": model,
            "effort": effort,
            "is_override": workflow in overrides,
            # GW3.2 (b): display meta (role + description + advisory recommendation)
            # rides alongside the route. ADVISORY ONLY — never changes routing.
            "meta": mrs.WORKFLOW_META.get(workflow),
        }
    managed = [
        {"workflow": wf, "description": desc, "meta": mrs.WORKFLOW_META.get(wf)}
        for wf, desc in mrs.MANAGED_WORKFLOWS.items()
    ]
    return {"routes": routes, "managed": managed}


@router.get("/models")
def get_models():
    return _models_payload()


@router.put("/models")
def put_models(body: PutModelsRequest):
    """Persist one or more route overrides ATOMICALLY. A managed/unknown workflow
    or a bad alias is a 422 (no dead assignment); effort is already enum-validated
    at parse. Every override is validated FIRST (dry-run), then the whole batch is
    written in a SINGLE ``update_one`` (mrs.set_routes) — so a mid-batch DB error
    can't leave earlier overrides written, and the write targets only each entry's
    own ``overrides.<wf>`` subfield (a concurrent single-workflow save survives).
    Nothing is written unless the whole body is valid."""
    for workflow, override in body.overrides.items():
        effort = override.effort.value if override.effort else None
        if not mrs.route_is_valid(workflow, override.model, effort):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"'{workflow}' is not a routable workflow, "
                    f"'{override.model}' is not one of opus|sonnet|haiku|fable, "
                    f"or effort '{effort}' is not allowed on that model "
                    f"(effort requires opus|sonnet|fable — not haiku)."
                ),
            )
    mrs.set_routes(
        {workflow: (override.model,
                    override.effort.value if override.effort else None)
         for workflow, override in body.overrides.items()}
    )
    return _models_payload()


@router.post("/models/reset/{workflow}")
def reset_model(workflow: str):
    """Clear one override back to its code default. A managed/unknown workflow is
    422; a valid workflow with no existing override is idempotent 200 (the
    service's ``None`` on a missing doc is ambiguous — disambiguate here, §5.2)."""
    if workflow in mrs.MANAGED_WORKFLOWS or workflow not in mrs.DEFAULT_MODEL_ROUTES:
        raise HTTPException(
            status_code=422, detail=f"'{workflow}' is not a routable workflow."
        )
    mrs.reset_route(workflow)  # idempotent — a no-op when there was no override
    model, effort = mrs.get_route(workflow)
    return {"workflow": workflow, "model": model, "effort": effort,
            "is_override": False}


# --- Ledger (DM4) ------------------------------------------------------------


def _parse_ts(
    value: Optional[str], tz_offset_minutes: Optional[int] = None
) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"invalid datetime: {value}")
    # The Ledger panel's <input type="datetime-local"> posts a tz-NAIVE string —
    # the user's LOCAL wall-clock time. Interpreting it as UTC shifts the window
    # by the user's offset (wrong for any non-UTC user), and a naive value would
    # also TypeError the export's min(ts_to, t0) into a 500. If the client sends
    # its `new Date().getTimezoneOffset()` as ``tz_offset_minutes`` we convert
    # the local time to the correct UTC instant (UTC = local + offset); absent
    # that, we fall back to treating the naive value as UTC (documented
    # limitation — correct only for UTC users). A value that already carries a
    # tz offset is respected as-is.
    if parsed.tzinfo is None:
        if tz_offset_minutes is not None:
            parsed = parsed + timedelta(minutes=tz_offset_minutes)
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _project_ids_by_title(title: str) -> list:
    """Story ids whose title matches ``title`` (case-insensitive substring; regex-
    escaped so punctuation matches literally). Excludes soft-deleted stories. Used
    to search the ledger by story title instead of raw project id (GW 3.8 PR2)."""
    rows = db.db.projects.find(
        {"title": {"$regex": re.escape(title), "$options": "i"}, "deleted_at": None},
        {"_id": 1},
    )
    return [str(r["_id"]) for r in rows]


def _titles_by_ids(project_ids: list) -> dict:
    """One query: ledger ``project_id`` (stored as a STRING) -> current story title
    (GW 3.8 R2, UAT #4 — the ledger grid's 2nd column). Ids that don't resolve
    (deleted, legacy, or non-ObjectId) are simply absent from the map, so the row
    renders a dash rather than erroring."""
    obj_by_str: dict = {}
    for pid in {p for p in project_ids if p}:
        try:
            obj_by_str[ObjectId(pid)] = pid
        except (InvalidId, TypeError):
            continue  # a legacy/non-ObjectId project_id simply has no title
    if not obj_by_str:
        return {}
    rows = db.db.projects.find({"_id": {"$in": list(obj_by_str)}}, {"title": 1})
    return {obj_by_str[r["_id"]]: r.get("title") for r in rows}


def _ledger_filter(
    project_id: Optional[str],
    workflow: Optional[str],
    model: Optional[str],
    outcome: Optional[str],
    ts_from: Optional[datetime],
    ts_to: Optional[datetime],
    output_q: Optional[str] = None,
    prompt_q: Optional[str] = None,
    project_ids: Optional[list] = None,
) -> dict:
    flt: dict = {}
    # A title search resolves to a SET of ids (``project_ids``); it takes precedence
    # over an exact ``project_id``. An empty set means "no story matched" — emit an
    # impossible ``$in: []`` so the ledger returns nothing rather than everything.
    if project_ids is not None:
        flt["project_id"] = {"$in": project_ids}
    elif project_id:
        flt["project_id"] = project_id
    if workflow:
        flt["workflow"] = workflow
    if model:
        flt["model"] = model
    # ``unlabeled`` (Binding 4) is a synthetic outcome value = "no outcome recorded
    # yet, and not an error": pre-3.0 rows plus any not-yet-decided decision rows.
    # Error rows are excluded (they display as ``error``, never ``unlabeled``).
    if outcome == "unlabeled":
        flt["outcome"] = None
        flt["is_error"] = {"$ne": True}
    elif outcome:
        flt["outcome"] = outcome
    # DM3: case-insensitive substring search over the stored output/prompt text.
    # The term is regex-ESCAPED so a user pasting manuscript prose (with (), [], .)
    # matches literally instead of as a pattern.
    if output_q:
        flt["output"] = {"$regex": re.escape(output_q), "$options": "i"}
    if prompt_q:
        flt["prompt"] = {"$regex": re.escape(prompt_q), "$options": "i"}
    if ts_from or ts_to:
        rng: dict = {}
        if ts_from:
            rng["$gte"] = ts_from
        if ts_to:
            rng["$lte"] = ts_to
        flt["ts"] = rng
    return flt


# Radius of context (chars each side of the first hit) in a search snippet.
_SNIPPET_RADIUS = 60


def _match_snippet(text: Optional[str], term: str) -> Optional[str]:
    """A ``±_SNIPPET_RADIUS``-char window around the FIRST case-insensitive hit of
    ``term`` in ``text``, ellipsized at any truncated edge. ``None`` if there is no
    hit (or no text). Computed in Python from the searched field — the full blob is
    NEVER returned in the list."""
    if not text or not term:
        return None
    idx = text.lower().find(term.lower())
    if idx < 0:
        return None
    start = max(0, idx - _SNIPPET_RADIUS)
    end = min(len(text), idx + len(term) + _SNIPPET_RADIUS)
    snippet = text[start:end]
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet = snippet + "…"
    return snippet


# Metadata projection — the list never carries prompt/output text (§5.3).
# Phase 5 adds ``label``/``category`` (DM1 annotations); ``effort`` is added by
# Task 5 alongside the output/prompt search.
_META_FIELDS = ("workflow", "provider", "model", "project_id", "job_id",
                "input_tokens", "output_tokens", "cache_read_tokens",
                "cache_write_tokens", "cost_usd", "duration_ms",
                "is_error", "outcome", "label", "category", "effort")

# Inclusion projection so the multi-KB prompt/output blobs are never READ off the
# wire for the list (they'd only be discarded). ``_id``/``ts`` complete the row.
_LIST_PROJECTION = {field: 1 for field in _META_FIELDS}
_LIST_PROJECTION["ts"] = 1


def _metadata_row(entry: dict) -> dict:
    row = {"id": entry.get("_id"), "ts": entry.get("ts")}
    for field in _META_FIELDS:
        row[field] = entry.get(field)
    return row


@router.get("/ledger")
def list_ledger(
    project_id: Optional[str] = Query(default=None),
    project_title: Optional[str] = Query(default=None),
    workflow: Optional[str] = Query(default=None),
    model: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    ts_from: Optional[str] = Query(default=None),
    ts_to: Optional[str] = Query(default=None),
    tz_offset_minutes: Optional[int] = Query(default=None),
    output_q: Optional[str] = Query(default=None),
    prompt_q: Optional[str] = Query(default=None),
    # No `pattern` here: the ONE whitelist is ``_SORT_FIELDS`` (validated in the
    # body below). A duplicate regex could drift from the dict — a value the
    # pattern admits but the dict lacks would KeyError, and a dict grown without
    # the pattern would 422 as a mystery. `sort_dir` keeps its two-value pattern.
    sort_by: Optional[str] = Query(default=None),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=500),
):
    """Filtered, paginated ledger metadata (no prompt/output text — that lives at
    the detail endpoint). Sorted newest-first by default; ``sort_by``/``sort_dir``
    (whitelisted — see ``_SORT_FIELDS``) sort the FULL filtered set server-side,
    not just the current page. ``tz_offset_minutes`` (the client's
    ``new Date().getTimezoneOffset()``) makes a tz-naive datetime-local bound
    resolve in the user's timezone rather than UTC.

    ``output_q``/``prompt_q`` (DM3) case-insensitively search the stored
    output/prompt text; each matched row carries a ``match_snippet`` (a small
    window around the first hit) — the full blob is still never returned in the
    list."""
    # Validate ``sort_by`` against the SINGLE whitelist (no duplicate regex to
    # drift) BEFORE it indexes ``_SORT_FIELDS`` below — an unknown field is a
    # clear 422, never a KeyError 500.
    if sort_by and sort_by not in _SORT_FIELDS:
        raise HTTPException(status_code=422, detail=f"Unknown sort field: {sort_by}")
    project_ids = _project_ids_by_title(project_title) if project_title else None
    flt = _ledger_filter(project_id, workflow, model, outcome,
                         _parse_ts(ts_from, tz_offset_minutes),
                         _parse_ts(ts_to, tz_offset_minutes),
                         output_q=output_q, prompt_q=prompt_q,
                         project_ids=project_ids)
    # When searching, add ONLY the searched field to the projection so the snippet
    # can be sliced in Python — never both blobs, never for a non-search list.
    search_field = "output" if output_q else ("prompt" if prompt_q else None)
    search_term = output_q or prompt_q
    projection = dict(_LIST_PROJECTION)
    if search_field:
        projection[search_field] = 1
    total = db.db[LEDGER].count_documents(flt)
    # Whitelist-mapped sort field ONLY — never a client-supplied raw field name.
    # A non-ts sort adds a ts-desc tiebreak so equal-value rows stay stable.
    field = _SORT_FIELDS[sort_by or "ts"]
    direction = 1 if sort_dir == "asc" else -1
    sort_spec = [(field, direction)] + ([("ts", -1)] if field != "ts" else [])
    cursor = (db.db[LEDGER].find(flt, projection).sort(sort_spec)
              .skip((page - 1) * limit).limit(limit))
    # Materialize the page so we can resolve every distinct project_id -> title in
    # ONE query (UAT #4), rather than a lookup per row.
    entries = list(cursor)
    titles = _titles_by_ids([e.get("project_id") for e in entries])

    def _row(entry: dict) -> dict:
        row = _metadata_row(entry)
        row["project_title"] = titles.get(entry.get("project_id"))
        if search_field:
            row["match_snippet"] = _match_snippet(entry.get(search_field),
                                                  search_term)
        return row

    return {
        "entries": [_row(e) for e in entries],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/ledger/export")
def export_ledger(
    project_id: Optional[str] = Query(default=None),
    project_title: Optional[str] = Query(default=None),
    workflow: Optional[str] = Query(default=None),
    model: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    ts_from: Optional[str] = Query(default=None),
    ts_to: Optional[str] = Query(default=None),
    tz_offset_minutes: Optional[int] = Query(default=None),
):
    """Stream the filtered ledger as jsonl (full rows, one per line), bounded at
    ``ts <= t0`` snapshotted now. ``X-Total-Count`` is computed from the SAME
    bounded query so the closer's ``wc -l`` == ``countDocuments`` holds even if a
    background job inserts a row mid-stream (DM4 race guard).

    The t0 bound is TIGHTEN-ONLY (min-bound): it must never REPLACE a
    caller-supplied ``ts_to`` that is already earlier than t0 — a writer
    filtering to a past ``ts_to`` must see exactly that window, not every row
    up to the present. ``tz_offset_minutes`` resolves a tz-naive datetime-local
    bound in the user's timezone (see :func:`list_ledger`)."""
    t0 = datetime.now(timezone.utc)
    project_ids = _project_ids_by_title(project_title) if project_title else None
    flt = _ledger_filter(project_id, workflow, model, outcome,
                        _parse_ts(ts_from, tz_offset_minutes),
                        _parse_ts(ts_to, tz_offset_minutes),
                        project_ids=project_ids)
    upper = flt.get("ts", {})
    if not isinstance(upper, dict):
        upper = {}
    existing_lte = upper.get("$lte")
    upper["$lte"] = min(existing_lte, t0) if existing_lte is not None else t0
    flt["ts"] = upper

    total = db.db[LEDGER].count_documents(flt)

    def generate():
        for entry in db.db[LEDGER].find(flt).sort("ts", -1):
            entry = dict(entry)
            entry["id"] = entry.pop("_id", None)
            yield json.dumps(entry, default=str) + "\n"

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": "attachment; filename=ledger.jsonl",
            "X-Total-Count": str(total),
        },
    )


# --- Ledger annotations + category set (Phase 5, DM1) ------------------------


class LabelBody(BaseModel):
    """Partial annotation update for a Trace-Ledger row. Every field is optional;
    only the fields the client actually SENDS are written (``exclude_unset``
    distinguishes an omitted field from an explicit ``null`` that CLEARS one)."""
    label: Optional[str] = None
    category: Optional[str] = None
    prompt_feedback: Optional[str] = None
    output_feedback: Optional[str] = None


class CategoryBody(BaseModel):
    name: str


# NOTE: ``/ledger/categories`` MUST be declared BEFORE ``/ledger/{entry_id}`` —
# FastAPI matches routes in definition order, so the catch-all id route would
# otherwise swallow "categories" as an entry_id.
@router.get("/ledger/categories")
def get_ledger_categories():
    """The stored Trace-Ledger category set (seeds the five spec categories on
    first read). Separate taxonomy from calibration EvalDimension (Binding 1)."""
    return {"categories": ledger_categories_service.get_categories()}


@router.post("/ledger/categories")
def add_ledger_category(body: CategoryBody):
    """Add a category (normalized + deduped) and return the full set."""
    return {"categories": ledger_categories_service.add_category(body.name)}


@router.patch("/ledger/{entry_id}/label")
def patch_ledger_label(entry_id: str, body: LabelBody):
    """Set the good/bad label, category, and ≤500-char prompt/output feedback on
    one ledger row. 404 for an unknown id; 422 for a bad label, an unknown
    category, or oversize feedback. Returns the updated row."""
    if db.db[LEDGER].find_one({"_id": entry_id}, {"_id": 1}) is None:
        raise HTTPException(status_code=404, detail="Ledger entry not found")
    try:
        updated = ledger_annotations_service.set_annotation(
            entry_id, **body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if updated is not None:
        return updated
    # set_annotation returned None: either a swallowed write failure (the row
    # is still there, stale) or the row vanished between the existence check
    # above and the write — disambiguate honestly instead of trusting a
    # blind re-fetch (which would 500 on a vanished row or silently return
    # the stale row as a false 200).
    entry = db.db[LEDGER].find_one({"_id": entry_id})
    if entry is None:
        raise HTTPException(status_code=404, detail="Ledger entry not found")
    if body.model_dump(exclude_unset=True):
        raise HTTPException(status_code=500, detail="Ledger annotation write failed")
    entry = dict(entry)
    entry["id"] = entry.pop("_id", None)
    return entry


@router.get("/ledger/{entry_id}")
def get_ledger_entry(entry_id: str):
    """The complete ledger row — full prompt/system_prompt/output, never
    truncated (§5.3, FDD §2.9). 404 if unknown."""
    entry = db.db[LEDGER].find_one({"_id": entry_id})
    if entry is None:
        raise HTTPException(status_code=404, detail="Ledger entry not found")
    entry = dict(entry)
    entry["id"] = entry.pop("_id", None)
    return entry


# --- Rules counters (DM2) ----------------------------------------------------


@router.get("/rules/counters")
def rule_counters(rule_ids: List[str] = Query(default_factory=list)):
    """Lifetime fired/dismissed counters (+ retire hint) for the given rules."""
    return {"counters": rule_stats_service.rule_counters_bulk(rule_ids)}
