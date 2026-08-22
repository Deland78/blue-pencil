"""Review persistence (Phase 2, docs/fdd.md §2.3/§6).

Thin CRUD over two collections — ``reviews`` (letter + scorecard) and
``review_issues`` (one margin comment each). All handlers are sync ``def``
(sync PyMongo throughout). The review *pipeline* (review_pipeline.py) owns the
AI work and calls the ``persist_*`` / ``set_*`` helpers here; the Task-6 router
will consume ``get_review`` / ``list_reviews``. No AI, no anchoring here.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set

from app.core.database import db
from app.models.review import Review, ReviewIssue, ScoreEntry
from app.services.job_service import ORPHANED_ERROR_PREFIX
from app.services.time_utils import age_exceeds

REVIEWS = "reviews"
ISSUES = "review_issues"

# How long a review may sit at the ``job_id="pending"`` sentinel before it is
# treated as an orphan (created but its background job never got submitted — a
# crash in the create->submit_job window). Below this it's the normal, expected
# gap and still counts as live. (GW3 P0)
PENDING_GRACE_SECONDS = 60


# --- reviews -----------------------------------------------------------------


def create_review(
    project_id: str,
    version_number: Optional[int],
    depth: str,
    job_id: str,
    persona: str = "house-editor",
    basis: str = "manuscript",
) -> dict:
    review = Review(
        project_id=project_id,
        version_number=version_number,
        depth=depth,
        job_id=job_id,
        persona=persona,
        basis=basis,
    )
    db.db[REVIEWS].insert_one(review.model_dump(by_alias=True))
    return db.db[REVIEWS].find_one({"_id": review.id})


def get_review_doc(review_id: str) -> Optional[dict]:
    """The raw review document (no issues joined)."""
    return db.db[REVIEWS].find_one({"_id": review_id})


def has_running_review(project_id: str) -> bool:
    """True while any review for the project is genuinely in flight.

    Self-heal: a "running" review whose job is terminal or MISSING is an
    orphan (a dev-server reload kills job threads but leaves review rows
    behind) — it is marked failed here and does not count, so a stale row can
    never wedge the one-review-in-flight guard forever. A review still at the
    "pending" sentinel counts as live only within ``PENDING_GRACE_SECONDS`` of
    creation (the normal create->submit_job gap); a sentinel older than that is
    an orphan (a crash before ``submit_job`` left it pending forever) and is
    reaped here, so it can never wedge the guard.
    """
    from app.services import job_service

    live = False
    for review in db.db[REVIEWS].find({"project_id": project_id, "status": "running"}):
        job_id = review.get("job_id")
        if job_id == "pending":
            created_at = review.get("created_at")
            # None policy (explicit): a sentinel with no timestamp can't be
            # protected by the grace window — treat it as stale.
            if created_at is None or age_exceeds(created_at, PENDING_GRACE_SECONDS):
                # CONDITIONAL reap (review fix F): filter on the exact state
                # that justified it — if the submitter attached a real job id
                # (or the status moved) between our read and this write, the
                # reap must miss, not fail a genuinely-running review.
                db.db[REVIEWS].update_one(
                    {"_id": review["_id"], "job_id": "pending",
                     "status": "running"},
                    {"$set": {"status": "failed",
                              "error": f"{ORPHANED_ERROR_PREFIX} created but its "
                                       "job was never submitted (crash before "
                                       "submit_job?)"}},
                )
            else:
                live = True
            continue
        job = job_service.get_job(job_id) if job_id else None
        if job is not None and job.get("status") not in job_service.TERMINAL_STATES:
            live = True
        else:
            # Same conditional shape: only reap while the row still carries the
            # job id we just found terminal/missing, and is still "running".
            db.db[REVIEWS].update_one(
                {"_id": review["_id"], "job_id": job_id, "status": "running"},
                {"$set": {"status": "failed",
                          "error": f"{ORPHANED_ERROR_PREFIX} its job vanished "
                                   "(server restart?)"}},
            )
    return live


def count_running_reviews(project_id: str) -> int:
    """Raw count of reviews in status "running" (no staleness filtering — the
    caller runs has_running_review first, which heals stale rows)."""
    return db.db[REVIEWS].count_documents(
        {"project_id": project_id, "status": "running"}
    )


def reap_orphaned_reviews() -> int:
    """Mark every non-terminal review failed at BOOT. Mirrors
    :func:`job_service.reap_orphaned_jobs`: a review runs on the SAME daemon-thread
    model (review_pipeline submits a job), so a server restart kills the worker but
    leaves the review row behind. "running" is the only non-terminal review status
    ever written (the model default; terminal states are "done"/"failed"), and it
    also covers a review still parked at the ``job_id="pending"`` sentinel. Without
    this, a restart's orphaned reviews have no boot cleanup — the lazy
    :func:`has_running_review` heal only fires when someone next asks. Idempotent:
    a 2nd call finds no "running" rows → returns 0. Returns the modified count."""
    result = db.db[REVIEWS].update_many(
        {"status": "running"},
        {"$set": {"status": "failed",
                  "error": f"{ORPHANED_ERROR_PREFIX} its job vanished "
                           "(server restart?)"}},
    )
    return result.modified_count


def get_review(review_id: str) -> Optional[dict]:
    """A review with its issues joined and grouped.

    Issues split into ``anchored`` (rendered inline in the manuscript) and
    ``general_notes`` (quote could not be anchored — shown in the letter rail
    so the note is never silently dropped). Anchored issues are sorted in
    manuscript order — (block position, start offset) — server-side, so the
    frontend's next/previous-comment navigation is a plain iteration.
    """
    review = db.db[REVIEWS].find_one({"_id": review_id})
    if review is None:
        return None
    issues = list(db.db[ISSUES].find({"review_id": review_id}))
    anchored = [i for i in issues if i.get("anchor")]
    order = _block_order(review["project_id"], review.get("version_number"))
    anchored.sort(key=lambda i: (
        order.get(i["anchor"].get("block_id"), len(order)),  # unknown blocks last
        i["anchor"].get("start", 0),
    ))
    review["anchored"] = anchored
    review["general_notes"] = [i for i in issues if not i.get("anchor")]
    return review


# --- letter citation pids (GW3 Phase 2, Group E) -----------------------------
#
# The Editor's-letter galley document (frontend LetterDoc.tsx + letterMd.tsx)
# stamps a stable ``data-pid`` on every citable element. A ``[cite:letter:<pid>]``
# marker the model emits at the table is only honoured if <pid> is one the letter
# actually renders — so the table pipeline validates against the SAME pid set the
# frontend produces. The two derivations MUST stay byte-identical; this mirrors
# them element-for-element (see the referenced components):
#
#   greeting  ``lt-{rid}-greet``   — only when the letter_md has no own "Dear …"
#   prose     ``lt-{rid}-open-{i}``— one per toBlocks() block (heading OR para),
#                                     0-indexed, INCLUDING the heading+trailing-
#                                     prose split (a "## H\nprose" block → TWO)
#   scores    ``score-{dimension}``— one per scorecard row
#   plan      ``plan-{issue_id}``  — one per OPEN issue (anchored + general_notes)
#   sign-off  ``lt-{rid}-sign``
#
# ``review`` is a joined doc (get_review) carrying letter_md, scorecard, and the
# grouped anchored/general_notes issue lists.

# One toBlocks() block boundary: markdown paragraphs split on BLANK lines.
_LETTER_BLOCK_SPLIT = re.compile(r"\n{2,}")
# A leading ``#``/``##``/``###`` heading on a block's first line (letterMd.toBlocks).
_LETTER_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_LETTER_WS = re.compile(r"\s+")
# mdHasGreeting: a block whose text opens with "Dear" (LetterDoc.mdHasGreeting).
_LETTER_DEAR = re.compile(r"^dear\b", re.IGNORECASE)


def _letter_block_texts(md: str) -> List[str]:
    """Replicate letterMd.toBlocks() block boundaries → the text of each block,
    in order (heading text and split-off trailing prose each count as a block)."""
    out: List[str] = []
    for raw in _LETTER_BLOCK_SPLIT.split(md or ""):
        block = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not block:
            continue
        lines = block.split("\n")
        heading = _LETTER_HEADING.match(lines[0].strip())
        if heading:
            out.append(heading.group(2).strip())
            rest = _LETTER_WS.sub(" ", " ".join(lines[1:])).strip()
            if rest:
                out.append(rest)
        else:
            out.append(_LETTER_WS.sub(" ", block).strip())
    return out


def letter_citation_pids(review: Optional[dict]) -> Set[str]:
    """The full set of ``data-pid`` values the letter galley doc renders for
    ``review`` — the valid targets for a ``[cite:letter:<pid>]`` marker. Mirrors
    LetterDoc.tsx / letterMd.tsx exactly (see module note). Empty set for a
    None/letter-less review (best-effort — a missing letter simply cites nothing).
    """
    if not review:
        return set()
    rid = review.get("_id") or review.get("id")
    if not rid:
        return set()
    pids: Set[str] = set()

    blocks = _letter_block_texts(review.get("letter_md") or "")
    # The house greeting renders only when the letter_md brings none of its own.
    if not any(_LETTER_DEAR.match(t) for t in blocks):
        pids.add(f"lt-{rid}-greet")
    for i in range(len(blocks)):
        pids.add(f"lt-{rid}-open-{i}")

    for score in review.get("scorecard") or []:
        dim = score.get("dimension") if isinstance(score, dict) else None
        if dim:
            pids.add(f"score-{dim}")

    # "The plan": OPEN issues only (anchored first, then general notes), matching
    # LetterDoc's planByRank filter. A joined review carries the grouped lists; a
    # raw review (no groups) contributes none.
    for issue in list(review.get("anchored") or []) + list(review.get("general_notes") or []):
        if issue.get("state") == "open":
            iid = issue.get("_id") or issue.get("id")
            if iid:
                pids.add(f"plan-{iid}")

    pids.add(f"lt-{rid}-sign")
    return pids


def latest_letter_pids(project_id: str) -> Set[str]:
    """The letter-citation pids for the project's MOST RECENT review (the one the
    galley's Editor's-Letter tab shows). Best-effort: no reviews, or a read
    failure, yields an empty set (the marker validator then drops letter cites)."""
    reviews = list_reviews(project_id)
    if not reviews:
        return set()
    joined = get_review(reviews[0]["_id"])
    return letter_citation_pids(joined)


def _block_order(project_id: str, version_number: Optional[int]) -> Dict[str, int]:
    """Map block_id -> document position, from the reviewed version's blocks
    (anchors reference that snapshot) with the live manuscript as fallback."""
    from app.services import document_service

    blocks: List[dict] = []
    if version_number:
        version = document_service.get_version(project_id, version_number)
        blocks = (version or {}).get("blocks") or []
    if not blocks:
        manuscript = document_service.get_or_create_manuscript(project_id)
        blocks = manuscript.get("blocks", [])
    return {b["id"]: i for i, b in enumerate(blocks)}


_SEVERITIES = ("must", "should", "could", "strength")


def list_reviews(project_id: str) -> List[dict]:
    """Newest-first review summaries with per-severity issue counts."""
    reviews = list(
        db.db[REVIEWS].find({"project_id": project_id}).sort("created_at", -1)
    )
    for review in reviews:
        issues = db.db[ISSUES].find({"review_id": review["_id"]}, {"severity": 1})
        counts = {s: 0 for s in _SEVERITIES}
        for issue in issues:
            sev = issue.get("severity")
            if sev in counts:
                counts[sev] += 1
        review["severity_counts"] = counts
    return reviews


# --- pipeline write helpers --------------------------------------------------


def set_status(review_id: str, status: str, *,
               expected_status: Optional[str] = None, **fields: Any) -> bool:
    """Set the review's status (+ extra fields). With ``expected_status`` the
    write is conditional — it only lands while the stored status still equals
    it, so a reaped (failed) review can never be resurrected to "done" by a
    job thread that raced the reap (review fix F). Returns True iff written."""
    filt: Dict[str, Any] = {"_id": review_id}
    if expected_status is not None:
        filt["status"] = expected_status
    result = db.db[REVIEWS].update_one(
        filt, {"$set": {"status": status, **fields}}
    )
    return result.matched_count > 0


def set_version(review_id: str, version_number: int) -> None:
    db.db[REVIEWS].update_one(
        {"_id": review_id}, {"$set": {"version_number": version_number}}
    )


def set_job_id(review_id: str, job_id: str) -> bool:
    """Attach the running job's id without touching status (avoids racing a job
    thread that may already have advanced the review's status). REFUSES when
    the review was already reaped/failed (review fix F): attaching a live job
    id to a failed row would make it look running again. Returns True iff
    attached."""
    result = db.db[REVIEWS].update_one(
        {"_id": review_id, "status": {"$ne": "failed"}},
        {"$set": {"job_id": job_id}},
    )
    return result.matched_count > 0


def persist_letter(
    review_id: str,
    letter_md: str,
    scorecard: List[ScoreEntry],
    ledger_entry_id: Optional[str],
) -> None:
    db.db[REVIEWS].update_one(
        {"_id": review_id},
        {"$set": {
            "letter_md": letter_md,
            "scorecard": [s.model_dump(mode="json") for s in scorecard],
            "ledger.letter": ledger_entry_id,
        }},
    )


def persist_issues(review_id: str, issues: List[ReviewIssue], ledger_entry_id: Optional[str]) -> None:
    if issues:
        db.db[ISSUES].insert_many([i.model_dump(by_alias=True) for i in issues])
    db.db[REVIEWS].update_one(
        {"_id": review_id}, {"$set": {"ledger.comments": ledger_entry_id}}
    )


# --- issue accessors ---------------------------------------------------------


def get_issue(issue_id: str) -> Optional[dict]:
    return db.db[ISSUES].find_one({"_id": issue_id})


def list_issues(review_id: str) -> List[dict]:
    return list(db.db[ISSUES].find({"review_id": review_id}))


def set_pending_fix(issue_id: str, pending_fix: Optional[Dict[str, Any]]) -> bool:
    """Store (or clear) an issue's drafted fix. Returns True iff the write landed.

    Storing a NEW fix is gated on ``state == open``: a fix job that completes
    after the writer dismissed (or accepted another path on) the issue must not
    resurrect a live-looking pending fix on a closed note. The caller MUST
    check the return value — a refused store means the draft was discarded and
    the job must not act on its local copy (in particular: never auto-apply).
    Clearing (``None``) is unconditional and always True.
    """
    if pending_fix is None:
        db.db[ISSUES].update_one(
            {"_id": issue_id}, {"$set": {"pending_fix": None}}
        )
        return True
    result = db.db[ISSUES].update_one(
        {"_id": issue_id, "state": "open"}, {"$set": {"pending_fix": pending_fix}}
    )
    return result.matched_count == 1


def claim_pending_fix(issue_id: str) -> Optional[Dict[str, Any]]:
    """Atomically take an issue's pending fix (set it to None) and return it.

    Exactly one concurrent caller wins; the rest get ``None`` (nothing left to
    claim). BOTH the accept and reject fix paths go through this claim, so they
    are mutually exclusive on a drafted fix: a reject racing an accept (or two
    accepts / two rejects) can only have one caller act — the loser gets
    ``None`` and 409s. A state re-check alone does NOT close this race (accept
    can read the fix, then a reject clears it, then accept applies its stale
    copy); the atomic claim is what makes it safe.
    """
    before = db.db[ISSUES].find_one_and_update(
        {"_id": issue_id, "pending_fix": {"$ne": None}},
        {"$set": {"pending_fix": None}},
    )
    if before is None:
        return None
    return before.get("pending_fix")


def set_issue_state(issue_id: str, state: str, **fields: Any) -> None:
    """Move an issue to a lifecycle state (open/applied/dismissed), plus any
    extra fields (e.g. ``dismiss_reason``)."""
    db.db[ISSUES].update_one(
        {"_id": issue_id}, {"$set": {"state": state, **fields}}
    )


def append_thread_message(issue_id: str, message: Dict[str, Any]) -> Optional[dict]:
    """Append one message to an issue's discussion thread; return the issue."""
    db.db[ISSUES].update_one(
        {"_id": issue_id}, {"$push": {"thread": message}}
    )
    return db.db[ISSUES].find_one({"_id": issue_id})
