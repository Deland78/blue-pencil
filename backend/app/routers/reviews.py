"""Reviews API + global rule lookup (Phase 2, docs/fdd.md §2.3).

Two routers live here:

* ``router`` — mounted under ``/projects/{project_id}/reviews``: request an
  editorial review (a background job), read a finished review with its issues
  grouped anchored/general, and act on a single issue (dismiss, draft a fix,
  accept/reject a fix — the per-issue discuss endpoint retired in Phase 2, the
  conversation moved to the table). All handlers are sync ``def`` — the app uses sync
  PyMongo throughout — and every handler first authorizes the project exactly
  like ``routers/documents.py``.
* ``rules_router`` — mounted under ``/rules``: fetch the exact text + metadata of
  one calibration/editorial rule by id (the letter and margin notes cite rule
  ids; this is the read behind those citations).

The router owns only HTTP translation, never business logic. In particular the
``actor`` on a write is NEVER client-supplied — each endpoint hardcodes it, so
the client can't launder an AI edit past the attribution write rules.
"""
from __future__ import annotations

from typing import Optional

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.database import db
from app.models.user import User
from app.routers.auth import get_current_user
from app.services import (
    document_service,
    ledger,
    review_service,
)
from app.services.document_service import StaleFixError, WriteRuleViolation
from app.services.job_service import submit_job
from app.services.project_helpers import get_project_or_404
from app.services.user_errors import to_user_message


def _require_db():
    db.ensure_connected()


router = APIRouter(dependencies=[Depends(_require_db)])
rules_router = APIRouter(dependencies=[Depends(_require_db)])


# --- request/response models -------------------------------------------------


class CreateReviewRequest(BaseModel):
    depth: str = "letter"


class DismissRequest(BaseModel):
    reason: Optional[str] = None


class FixRequest(BaseModel):
    auto_apply: bool = False


_VALID_DEPTHS = ("letter", "letter+comments")
_AI_ORIGINS = ("ai_draft", "ai_edit")


# --- helpers -----------------------------------------------------------------


def _with_id(doc: dict) -> dict:
    """Rename Mongo ``_id`` -> ``id`` for the response (jobs.py convention)."""
    doc = dict(doc)
    if "_id" in doc:
        doc["id"] = doc.pop("_id")
    return doc


def _project_or_404(project_id: str, current_user: User = Depends(get_current_user)) -> str:
    """Resolve + authorize the project; 404 if it doesn't exist for this user."""
    get_project_or_404(project_id, current_user.id)
    return project_id


def _issue_or_404(review_id: str, issue_id: str) -> dict:
    issue = review_service.get_issue(issue_id)
    if issue is None or issue.get("review_id") != review_id:
        raise HTTPException(status_code=404, detail="Issue not found")
    return issue


def _review_or_404(project_id: str, review_id: str) -> dict:
    review = review_service.get_review_doc(review_id)
    if review is None or review.get("project_id") != project_id:
        raise HTTPException(status_code=404, detail="Review not found")
    return review


def _live_block(project_id: str, block_id: Optional[str]) -> Optional[dict]:
    manuscript = document_service.get_or_create_manuscript(project_id)
    for block in manuscript.get("blocks", []):
        if block.get("id") == block_id:
            return block
    return None


def _find_rule(rule_id: str) -> Optional[dict]:
    """Fetch one editorial rule by id (ObjectId string). None if not found or
    the id is malformed."""
    try:
        oid = ObjectId(rule_id)
    except (InvalidId, TypeError):
        return None
    return db.db.editorial_rules.find_one({"_id": oid})


# --- reviews -----------------------------------------------------------------


@router.post("", status_code=202)
def request_review(
    project_id: str,
    body: CreateReviewRequest,
    _pid: str = Depends(_project_or_404),
):
    if body.depth not in _VALID_DEPTHS:
        raise HTTPException(
            status_code=422,
            detail=f"depth must be one of {_VALID_DEPTHS}",
        )
    # One review in flight per project: a double-click/StrictMode double-fire
    # must not bill two whole-manuscript Opus letter passes. This pre-check
    # also self-heals reviews orphaned by a server restart (see
    # has_running_review), so a stale "running" row never wedges this control.
    if review_service.has_running_review(project_id):
        raise HTTPException(
            status_code=409,
            detail="A review is already running for this project.",
        )
    # The reviewed version is resolved inside the job (it snapshots first);
    # store 0 as a placeholder and let run_review record the real number.
    review = review_service.create_review(
        project_id, version_number=0, depth=body.depth, job_id="pending"
    )
    review_id = review["_id"]

    # TOCTOU closure: two simultaneous requests can both pass the pre-check
    # before either insert lands. Insert-then-count is the arbiter — if more
    # than one running review now exists, abort OUR OWN (worst case both
    # abort: zero spend, the writer clicks again; never two bills). The job
    # is only submitted after this check passes.
    if review_service.count_running_reviews(project_id) > 1:
        review_service.set_status(
            review_id, "failed", error="duplicate simultaneous review request"
        )
        raise HTTPException(
            status_code=409,
            detail="A review is already running for this project.",
        )

    from app.services import review_pipeline

    def target(ctx):
        return review_pipeline.run_review(ctx, project_id, review_id, body.depth)

    try:
        job_id = submit_job("review", target, project_id=project_id)
    except Exception as exc:
        # Never strand a phantom "running" review when the job could not even
        # be submitted — it would wedge the one-in-flight guard forever. The
        # served ``error`` is sanitized (P1): a raw provider/internal string
        # must not reach GET /reviews/{id}; the raw exception re-raises to logs.
        review_service.set_status(
            review_id, "failed", error=to_user_message(exc)[:500]
        )
        raise
    review_service.set_job_id(review_id, job_id)
    return {"job_id": job_id, "review_id": review_id}


@router.get("")
def list_reviews(project_id: str, _pid: str = Depends(_project_or_404)):
    out = []
    for review in review_service.list_reviews(project_id):
        out.append({
            "id": review["_id"],
            "created_at": review.get("created_at"),
            "version_number": review.get("version_number"),
            "status": review.get("status"),
            "depth": review.get("depth"),
            "severity_counts": review.get("severity_counts", {}),
        })
    return out


@router.get("/{review_id}")
def get_review(project_id: str, review_id: str, _pid: str = Depends(_project_or_404)):
    _review_or_404(project_id, review_id)
    joined = review_service.get_review(review_id)
    if joined is None:
        raise HTTPException(status_code=404, detail="Review not found")
    out = _with_id(joined)
    out["anchored"] = [_with_id(i) for i in joined.get("anchored", [])]
    out["general_notes"] = [_with_id(i) for i in joined.get("general_notes", [])]
    return out


# --- issue actions -----------------------------------------------------------


@router.post("/{review_id}/issues/{issue_id}/dismiss")
def dismiss_issue(
    project_id: str,
    review_id: str,
    issue_id: str,
    body: DismissRequest,
    _pid: str = Depends(_project_or_404),
):
    review = _review_or_404(project_id, review_id)
    # Capture the issue (its rule_ids enrich the outcome event — Studio's
    # dismissed counter is a pure ledger aggregation over these, §5.1/V6). The
    # earlier code discarded this return.
    issue = _issue_or_404(review_id, issue_id)
    # State machine: only an OPEN note can be dismissed. Without this guard a
    # repeat dismiss pushes a SECOND {action:"dismissed"} outcome event, so the
    # Studio lifetime dismissed counter double-counts and the retire hint (>=3)
    # trips early. Mirror generate_fix/accept_fix's guard.
    if issue.get("state") != "open":
        state = issue.get("state") or "no longer open"
        raise HTTPException(
            status_code=409,
            detail=f"This note is {state} — it can't be dismissed again.",
        )
    review_service.set_issue_state(issue_id, "dismissed", dismiss_reason=body.reason)

    # Record the dismissal against the comments-pass ledger entry, if present.
    # The event carries the dismissed issue's rule_ids so rule_stats_service can
    # count "dismissed M" per rule straight off the ledger — no join.
    comments_entry = (review.get("ledger") or {}).get("comments")
    ledger.set_outcome(
        comments_entry,
        {"issue_id": issue_id, "action": "dismissed", "reason": body.reason,
         "rule_ids": list(issue.get("rule_ids") or [])},
    )
    return _with_id(review_service.get_issue(issue_id))


@router.post("/{review_id}/issues/{issue_id}/fix", status_code=202)
def generate_fix(
    project_id: str,
    review_id: str,
    issue_id: str,
    body: FixRequest,
    _pid: str = Depends(_project_or_404),
):
    _review_or_404(project_id, review_id)
    issue = _issue_or_404(review_id, issue_id)

    # Only open issues take fixes: a dismissed/applied issue must never get a
    # late fix job that resurrects a pending_fix on it.
    if issue.get("state") != "open":
        state = issue.get("state") or "no longer open"
        raise HTTPException(
            status_code=409,
            detail=f"This note is {state} — only open notes take fixes.",
        )

    # auto_apply is validated NOW, against the block's CURRENT stored origin: an
    # unaccepted AI fix may only touch AI-owned text. A writer-anchored (or
    # missing) block is rejected here so the job is never even submitted.
    if body.auto_apply:
        anchor = issue.get("anchor") or {}
        block = _live_block(project_id, anchor.get("block_id"))
        if block is None or block.get("origin") not in _AI_ORIGINS:
            raise HTTPException(
                status_code=403,
                detail="Auto-apply is only allowed on AI-written text; this "
                       "passage is yours to edit.",
            )

    from app.services import review_pipeline

    auto_apply = body.auto_apply

    def target(ctx):
        return review_pipeline.run_fix_generation(
            ctx, project_id, review_id, issue_id, auto_apply=auto_apply
        )

    job_id = submit_job(
        "review.fix", target, project_id=project_id,
        params={"issue_id": issue_id, "auto_apply": auto_apply},
    )
    return {"job_id": job_id}


@router.post("/{review_id}/issues/{issue_id}/fix/accept")
def accept_fix(
    project_id: str,
    review_id: str,
    issue_id: str,
    _pid: str = Depends(_project_or_404),
):
    _review_or_404(project_id, review_id)
    issue = _issue_or_404(review_id, issue_id)
    # State machine: only an OPEN issue's fix can be accepted — dismissing a
    # note and then accepting its stale fix must not rewrite the manuscript.
    if issue.get("state") != "open":
        state = issue.get("state") or "no longer open"
        raise HTTPException(
            status_code=409,
            detail=f"This note is {state} — its fix can no longer be accepted.",
        )
    # Claim the pending fix ATOMICALLY (parity with reject_fix). Reading it
    # non-atomically was a TOCTOU: a reject racing this accept clears pending_fix
    # in the window before our write, and accept would still apply its stale
    # copy — a rejected fix landing on the manuscript with both an 'accepted' and
    # a 'rejected' outcome logged. The claim makes accept and reject mutually
    # exclusive: whoever clears the fix first wins, the loser 409s. (A failed
    # apply below leaves the fix claimed — every failure mode here is
    # "regenerate", never "retry the same stale fix".)
    claimed = review_service.claim_pending_fix(issue_id)
    if claimed is None:
        raise HTTPException(
            status_code=409,
            detail="There is no drafted fix to accept — generate one first.",
        )
    try:
        # The writer's acceptance IS the accepted flag — this bypasses the AI
        # write rule by design. Offsets are the STORED anchor, never the client's.
        manuscript = document_service.apply_span(
            project_id,
            block_id=claimed["block_id"],
            start=claimed["start"],
            end=claimed["end"],
            matched_text=claimed["matched_text"],
            new_text=claimed["new_text"],
            job_id=claimed.get("job_id"),
            actor="ai",
            accepted=True,
        )
    except StaleFixError:
        raise HTTPException(
            status_code=409,
            detail="The text changed since this fix was drafted — regenerate it.",
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="The fix's block no longer exists.")
    except WriteRuleViolation:
        raise HTTPException(status_code=403, detail="This fix may not edit that block.")

    # Applied issues must not carry a live-looking fix (pending_fix was already
    # cleared by the claim above; this pins the lifecycle state).
    review_service.set_issue_state(issue_id, "applied")
    ledger.set_outcome(
        claimed.get("ledger_entry_id"),
        {"issue_id": issue_id, "action": "accepted"},
    )
    return _with_id(manuscript)


@router.post("/{review_id}/issues/{issue_id}/fix/reject")
def reject_fix(
    project_id: str,
    review_id: str,
    issue_id: str,
    _pid: str = Depends(_project_or_404),
):
    _review_or_404(project_id, review_id)
    _issue_or_404(review_id, issue_id)
    # Claim the pending fix atomically: exactly one caller wins the clear (a
    # reject racing another reject — or an accept that already consumed the
    # fix — finds nothing to claim and 409s; no duplicate ledger events).
    claimed = review_service.claim_pending_fix(issue_id)
    if claimed is None:
        raise HTTPException(
            status_code=409,
            detail="There is no drafted fix to reject.",
        )
    ledger.set_outcome(
        claimed.get("ledger_entry_id"),
        {"issue_id": issue_id, "action": "rejected"},
    )
    return _with_id(review_service.get_issue(issue_id))


# --- global rule lookup ------------------------------------------------------


@rules_router.get("/{rule_id}")
def get_rule(rule_id: str, current_user: User = Depends(get_current_user)):
    """The exact rule text + metadata behind a cited rule id. 404 if unknown."""
    doc = _find_rule(rule_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    doc = dict(doc)
    doc["_id"] = str(doc["_id"])  # ObjectId -> str before the id rename
    return _with_id(doc)
