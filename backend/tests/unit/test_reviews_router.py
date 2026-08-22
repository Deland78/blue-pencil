"""Tests for the reviews router + global rule lookup (Phase 2, Task 6).

The HTTP surface under ``/projects/{project_id}/reviews`` (request a review,
read it grouped, and act on individual issues) plus ``/rules/{rule_id}``.

TestClient + mongomock fixtures from conftest, local-profile mode so no auth
headers are needed (mirrors test_documents_router.py). The provider factory is
monkeypatched everywhere a synchronous AI call could happen (discuss) — no unit
test makes a billed call. Fix-generation jobs run on the job service's worker
thread; tests wait for completion with the wait_for pattern from
test_job_service.py.
"""

import json
import threading
import time
import uuid

import pytest
from bson import ObjectId

from app.core.config import settings
from app.core.database import db
from app.models.review import IssueAnchor, ReviewIssue
from app.services import review_pipeline, review_service


@pytest.fixture()
def local_mode():
    original_mode = settings.LOCAL_MODE
    original_username = settings.LOCAL_USERNAME
    settings.LOCAL_MODE = True
    settings.LOCAL_USERNAME = "local"
    yield
    settings.LOCAL_MODE = original_mode
    settings.LOCAL_USERNAME = original_username


def _make_project(test_client, mock_db) -> str:
    test_client.get("/projects/")  # lazily creates the "local" user
    user = mock_db.users.find_one({"username": "local"})
    result = mock_db.projects.insert_one({
        "title": "T",
        "owner_id": str(user["_id"]),
        "genre": ["Science Fiction"],
        "target_audience": "General Audience",
        "description": "d",
        "deleted_at": None,
    })
    return str(result.inserted_id)


def wait_for(predicate, timeout=5.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


# --- fakes -------------------------------------------------------------------


class FakeResp:
    def __init__(self, content="", is_error=False, ledger_entry_id=None):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = ledger_entry_id
        self.deltas = []


class FakeProvider:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls = []

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, allowed_tools=None, max_turns=None,
             cache_prefix=None):
        self.calls.append({
            "prompt": prompt, "system_prompt": system_prompt, "workflow": workflow,
            "project_id": project_id, "job_id": job_id,
        })
        resp = self.scripts.pop(0) if self.scripts else FakeResp(content="ok")
        if on_delta and resp.deltas:
            for d in resp.deltas:
                on_delta(d)
        return resp


def install_pipeline_provider(monkeypatch, by_model):
    """Point run_review/run_fix_generation at scripted fakes (job-thread calls)."""
    def fake_get_provider(model="opus", effort="high", timeout=600):
        return by_model[model]
    monkeypatch.setattr(review_pipeline, "get_provider", fake_get_provider)


def letter_json(letter="Dear writer, this works.", score=7):
    return json.dumps({
        "letter_md": letter,
        "scorecard": [{
            "dimension": "pacing", "score": score,
            "anchor_sentence": "She walked slowly across the room.",
            "move_up": "Cut the walk.", "rule_ids": [],
        }],
    })


def comments_json(issues):
    return json.dumps({"issues": issues})


# Seed a manuscript document directly so we control block origins (save_blocks
# forces writer origin on new blocks).
def _seed_manuscript(project_id, blocks):
    db.db.documents.insert_one({
        "_id": uuid.uuid4().hex,
        "project_id": project_id,
        "kind": "manuscript",
        "blocks": blocks,
        "version_count": 0,
        "word_count": sum(len(b["text"].split()) for b in blocks),
    })


BLOCK_TEXT = "She walked slowly across the room."


# ---------------------------------------------------------------------------
# Review request + read
# ---------------------------------------------------------------------------


def test_request_review_submits_job_creates_running_review(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    opus = FakeProvider([FakeResp(content=letter_json())])
    install_pipeline_provider(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

    resp = test_client.post(f"/projects/{pid}/reviews", json={"depth": "letter"})
    assert resp.status_code == 202
    body = resp.json()
    assert "job_id" in body and "review_id" in body

    review = review_service.get_review_doc(body["review_id"])
    assert review is not None
    assert review["depth"] == "letter"
    # the running review exists immediately; the job finishes on its own thread
    assert wait_for(lambda: review_service.get_review_doc(body["review_id"])["status"] == "done")
    assert review_service.get_review_doc(body["review_id"])["job_id"] == body["job_id"]


def test_request_review_submit_failure_stores_sanitized_error(
    test_client, local_mode, mock_db, monkeypatch
):
    """P1 boundary 3: if the review job can't even be submitted, the phantom
    'running' review is marked failed — with a leak-free human error, never the
    raw provider/internal string (which GET /reviews/{id} would serve whole)."""
    from app.routers import reviews as reviews_router

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])

    def boom(*args, **kwargs):
        raise RuntimeError("Anthropic SDK error: 529 overloaded_error: Overloaded")
    monkeypatch.setattr(reviews_router, "submit_job", boom)

    # The failure still propagates (TestClient re-raises the server exception);
    # what matters is the state it left behind.
    with pytest.raises(RuntimeError):
        test_client.post(f"/projects/{pid}/reviews", json={"depth": "letter"})
    # the stranded review was marked failed with a sanitized error
    reviews = review_service.list_reviews(pid)
    assert reviews and reviews[0]["status"] == "failed"
    err = reviews[0]["error"]
    assert isinstance(err, str) and err.strip()
    for needle in ("Anthropic", "SDK error", "Traceback", "claude-", "/app/", "C:\\", "\\"):
        assert needle not in err, f"leaked {needle!r} in review error: {err!r}"


def test_get_review_groups_anchored_and_general_notes(
    test_client, local_mode, mock_db
):
    pid = _make_project(test_client, mock_db)
    review = review_service.create_review(pid, version_number=0, depth="letter+comments", job_id="j")
    rid = review["_id"]
    review_service.persist_letter(rid, "The letter.", [], "led-letter")
    anchored = ReviewIssue(
        review_id=rid, project_id=pid, severity="must", dimension="pacing",
        summary="drags", quote="walked slowly",
        anchor=IssueAnchor(block_id="b1", start=0, end=5, matched_text="walke"),
    )
    general = ReviewIssue(
        review_id=rid, project_id=pid, severity="could", dimension="voice",
        summary="unanchored note", quote="not found", anchor=None,
    )
    db.db.review_issues.insert_many([
        anchored.model_dump(by_alias=True), general.model_dump(by_alias=True)
    ])

    resp = test_client.get(f"/projects/{pid}/reviews/{rid}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == rid and "_id" not in body
    assert body["letter_md"] == "The letter."
    assert len(body["anchored"]) == 1
    assert len(body["general_notes"]) == 1
    assert all("id" in i and "_id" not in i for i in body["anchored"] + body["general_notes"])
    assert body["anchored"][0]["summary"] == "drags"
    assert body["general_notes"][0]["summary"] == "unanchored note"


def test_list_reviews_returns_summaries(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    review_service.create_review(pid, version_number=1, depth="letter", job_id="j")
    resp = test_client.get(f"/projects/{pid}/reviews")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert set(rows[0]) >= {"id", "status", "depth", "version_number", "severity_counts"}


def test_request_review_409s_while_one_is_running(test_client, local_mode, mock_db):
    """A double-click/StrictMode double-fire must not bill two whole-manuscript
    Opus passes: while any review for the project is non-terminal, a second
    request 409s and creates neither a review doc nor a job."""
    pid = _make_project(test_client, mock_db)
    # a running review with a genuinely LIVE job (the self-heal must not void it)
    review_service.create_review(pid, version_number=0, depth="letter", job_id="j-1")
    db.db.jobs.insert_one({"_id": "j-1", "type": "review", "project_id": pid,
                           "status": "running"})

    reviews_before = db.db.reviews.count_documents({})
    jobs_before = db.db.jobs.count_documents({})
    resp = test_client.post(f"/projects/{pid}/reviews", json={"depth": "letter"})
    assert resp.status_code == 409
    assert db.db.reviews.count_documents({}) == reviews_before
    assert db.db.jobs.count_documents({}) == jobs_before


def test_simultaneous_review_requests_never_bill_twice(
    test_client, local_mode, mock_db, monkeypatch
):
    """The guard must hold under a genuinely simultaneous double-fire (the
    check-then-insert TOCTOU): at most one job is ever submitted. Acceptable
    outcomes: one 202 + one 409, or both 409 (zero spend, writer clicks again).
    Never two 202s."""
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])

    # Hold any submitted job IN FLIGHT until both requests have been decided —
    # a real Opus pass takes a minute; an instant fake would let the first
    # review finish before the second request even checks, which is ordinary
    # sequential behavior, not the race under test.
    gate = threading.Event()

    class GatedProvider(FakeProvider):
        def chat(self, *args, **kwargs):
            gate.wait(timeout=10)
            return super().chat(*args, **kwargs)

    opus = GatedProvider([FakeResp(content=letter_json()), FakeResp(content=letter_json())])
    install_pipeline_provider(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

    barrier = threading.Barrier(2)
    statuses = []

    def fire():
        barrier.wait(timeout=5)
        resp = test_client.post(f"/projects/{pid}/reviews", json={"depth": "letter"})
        statuses.append(resp.status_code)

    threads = [threading.Thread(target=fire) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert sorted(statuses) in ([202, 409], [409, 409])   # never [202, 202]
    assert db.db.jobs.count_documents({"type": "review"}) <= 1

    # release the gated job (if any) and let it finish before teardown
    gate.set()
    assert wait_for(lambda: all(
        j["status"] in ("done", "failed")
        for j in db.db.jobs.find({"type": "review"})
    ))


def test_stale_running_review_does_not_wedge_new_requests(
    test_client, local_mode, mock_db, monkeypatch
):
    """A server reload kills job threads but leaves their reviews "running";
    that must not dead the request-review control forever. A running review
    whose job is missing (or terminal) is treated as stale: healed to failed,
    and the new request proceeds."""
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    # orphaned by a restart: review says running, but no such job exists
    stale = review_service.create_review(pid, version_number=0, depth="letter", job_id="j-gone")
    opus = FakeProvider([FakeResp(content=letter_json())])
    install_pipeline_provider(monkeypatch, {"opus": opus, "sonnet": FakeProvider([])})

    resp = test_client.post(f"/projects/{pid}/reviews", json={"depth": "letter"})
    assert resp.status_code == 202
    body = resp.json()
    assert wait_for(lambda: review_service.get_review_doc(body["review_id"])["status"] == "done")
    # the stale review was healed to a terminal state, not left wedging
    assert review_service.get_review_doc(stale["_id"])["status"] == "failed"


# ---------------------------------------------------------------------------
# Issue actions
# ---------------------------------------------------------------------------


def _seed_review_with_issue(pid, anchor=None, origin="ai_draft", pending_fix=None,
                            comments_ledger="led-comments", rule_ids=None,
                            state="open", review_status="done"):
    review = review_service.create_review(pid, version_number=0, depth="letter+comments", job_id="j")
    rid = review["_id"]
    # issue-action tests exercise finished reviews; keep "running" out of the
    # way of the one-in-flight guard unless a test opts in
    db.db.reviews.update_one({"_id": rid}, {"$set": {"status": review_status}})
    if comments_ledger is not None:
        db.db.reviews.update_one({"_id": rid}, {"$set": {"ledger.comments": comments_ledger}})
    issue = ReviewIssue(
        review_id=rid, project_id=pid, severity="must", dimension="pacing",
        summary="drags", quote="walked slowly", anchor=anchor,
        proposed_fix="tighten", pending_fix=pending_fix, rule_ids=rule_ids or [],
        state=state,
    )
    db.db.review_issues.insert_one(issue.model_dump(by_alias=True))
    return rid, issue.id


def test_dismiss_with_reason_ledger_event_recorded(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    rid, iid = _seed_review_with_issue(pid, comments_ledger="led-comments")
    # a ledger entry to receive the outcome event
    db.db.ledger_entries.insert_one({"_id": "led-comments", "outcome_events": [], "outcome": None})

    resp = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/dismiss",
        json={"reason": "not my style"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "dismissed"
    assert body["dismiss_reason"] == "not my style"
    entry = db.db.ledger_entries.find_one({"_id": "led-comments"})
    assert entry["outcome_events"][0]["issue_id"] == iid
    assert entry["outcome_events"][0]["action"] == "dismissed"
    assert entry["outcome_events"][0]["reason"] == "not my style"


def test_dismiss_appends_rule_ids_to_outcome_event(test_client, local_mode, mock_db):
    """The dismissal event carries the issue's rule_ids (V6/§5.1) so Studio's
    dismissed counter is a pure ledger aggregation — no join."""
    pid = _make_project(test_client, mock_db)
    rid, iid = _seed_review_with_issue(
        pid, comments_ledger="led-comments", rule_ids=["ruleA", "ruleB"]
    )
    db.db.ledger_entries.insert_one({"_id": "led-comments", "outcome_events": [], "outcome": None})

    resp = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/dismiss", json={"reason": "no"}
    )
    assert resp.status_code == 200
    entry = db.db.ledger_entries.find_one({"_id": "led-comments"})
    assert entry["outcome_events"][0]["rule_ids"] == ["ruleA", "ruleB"]
    # and the audit stamp is present
    assert entry["outcome_events"][0]["at"] is not None


def test_dismiss_twice_409s_and_counts_once(test_client, local_mode, mock_db):
    """N1: dismissing an ALREADY-dismissed issue must not push a SECOND outcome
    event. Studio's lifetime "dismissed" counter is a pure ledger aggregation
    over those events, and the retire hint trips at 3 — a repeat dismiss would
    double-count and trip it early. The second dismiss 409s (state guard,
    mirroring generate_fix/accept_fix) and the rule's dismissed count stays 1."""
    from app.services import rule_stats_service

    pid = _make_project(test_client, mock_db)
    rid, iid = _seed_review_with_issue(
        pid, comments_ledger="led-comments", rule_ids=["ruleA"]
    )
    db.db.ledger_entries.insert_one({"_id": "led-comments", "outcome_events": [], "outcome": None})

    first = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/dismiss", json={"reason": "no"}
    )
    assert first.status_code == 200

    second = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/dismiss", json={"reason": "no"}
    )
    assert second.status_code == 409

    entry = db.db.ledger_entries.find_one({"_id": "led-comments"})
    assert len(entry["outcome_events"]) == 1  # exactly one dismissed event
    assert rule_stats_service.rule_counters("ruleA")["dismissed"] == 1


def test_discuss_route_is_retired_404(test_client, local_mode, mock_db):
    """The per-issue synchronous discuss endpoint was retired in Phase 2 (the
    conversation moved to the desk/table.turn job). The route is gone: a POST to
    the old path no longer resolves (404/405)."""
    pid = _make_project(test_client, mock_db)
    rid, iid = _seed_review_with_issue(pid)
    resp = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/discuss",
        json={"text": "How should I tighten this?"},
    )
    assert resp.status_code in (404, 405)


def test_review_detail_still_serves_persisted_issue_thread(test_client, local_mode, mock_db):
    """Discuss is retired, but OLD thread data must stay readable: an issue with
    a persisted thread still surfaces that thread on the review-detail read."""
    pid = _make_project(test_client, mock_db)
    rid, iid = _seed_review_with_issue(pid)
    # a legacy discussion persisted before the endpoint was retired
    review_service.append_thread_message(iid, {"role": "writer", "text": "Why flagged?"})
    review_service.append_thread_message(iid, {"role": "editor", "text": "The adverb drags."})

    resp = test_client.get(f"/projects/{pid}/reviews/{rid}")
    assert resp.status_code == 200
    body = resp.json()
    issues = body["anchored"] + body["general_notes"]
    issue = next(i for i in issues if i["id"] == iid)
    assert [m["role"] for m in issue["thread"]] == ["writer", "editor"]
    assert issue["thread"][0]["text"] == "Why flagged?"
    assert issue["thread"][1]["text"] == "The adverb drags."


# ---------------------------------------------------------------------------
# Fix generate / accept / reject
# ---------------------------------------------------------------------------


def test_fix_generate_stores_pending_without_writing(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    anchor = IssueAnchor(block_id="b1", start=start, end=start + len("walked slowly"),
                         matched_text="walked slowly")
    rid, iid = _seed_review_with_issue(pid, anchor=anchor)

    sonnet = FakeProvider([FakeResp(content=json.dumps({"new_text": "strode"}), ledger_entry_id="led-fix")])
    install_pipeline_provider(monkeypatch, {"sonnet": sonnet})

    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix", json={})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    from app.services.job_service import get_job
    assert wait_for(lambda: get_job(job_id)["status"] == "done")

    stored = review_service.get_issue(iid)["pending_fix"]
    assert stored["new_text"] == "strode"
    # the manuscript itself is untouched — a pending fix is not a write
    doc = db.db.documents.find_one({"project_id": pid, "kind": "manuscript"})
    assert doc["blocks"][0]["text"] == BLOCK_TEXT


def test_fix_auto_apply_on_writer_anchor_403s_at_request_time(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    anchor = IssueAnchor(block_id="b1", start=start, end=start + len("walked slowly"),
                         matched_text="walked slowly")
    rid, iid = _seed_review_with_issue(pid, anchor=anchor)

    # No provider is installed: a 403 must fire before any job is submitted.
    jobs_before = db.db.jobs.count_documents({})
    resp = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix", json={"auto_apply": True}
    )
    assert resp.status_code == 403
    assert db.db.jobs.count_documents({}) == jobs_before  # never submitted


def test_fix_auto_apply_on_ai_block_applies(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "ai_draft", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    anchor = IssueAnchor(block_id="b1", start=start, end=start + len("walked slowly"),
                         matched_text="walked slowly")
    rid, iid = _seed_review_with_issue(pid, anchor=anchor)

    sonnet = FakeProvider([FakeResp(content=json.dumps({"new_text": "strode"}))])
    install_pipeline_provider(monkeypatch, {"sonnet": sonnet})

    resp = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix", json={"auto_apply": True}
    )
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    from app.services.job_service import get_job
    assert wait_for(lambda: get_job(job_id)["status"] == "done")

    doc = db.db.documents.find_one({"project_id": pid, "kind": "manuscript"})
    assert "strode" in " ".join(b["text"] for b in doc["blocks"])
    assert review_service.get_issue(iid)["state"] == "applied"


def test_fix_accept_applies_and_returns_manuscript(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    pending = {
        "block_id": "b1", "start": start, "end": start + len("walked slowly"),
        "matched_text": "walked slowly", "new_text": "strode",
        "job_id": "job-fix", "ledger_entry_id": "led-fix",
    }
    db.db.ledger_entries.insert_one({"_id": "led-fix", "outcome_events": [], "outcome": None})
    rid, iid = _seed_review_with_issue(pid, pending_fix=pending)

    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/accept")
    assert resp.status_code == 200
    body = resp.json()
    assert "id" in body and "_id" not in body
    assert "strode" in " ".join(b["text"] for b in body["blocks"])
    assert review_service.get_issue(iid)["state"] == "applied"
    entry = db.db.ledger_entries.find_one({"_id": "led-fix"})
    assert entry["outcome_events"][0]["action"] == "accepted"


def test_fix_accept_stale_409s(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer",
                            "text": "An entirely different sentence."}])
    pending = {
        "block_id": "b1", "start": 0, "end": 13,
        "matched_text": "walked slowly", "new_text": "strode",
        "job_id": "job-fix", "ledger_entry_id": None,
    }
    rid, iid = _seed_review_with_issue(pid, pending_fix=pending)

    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/accept")
    assert resp.status_code == 409
    assert "changed" in resp.json()["detail"].lower()


def test_fix_accept_no_pending_409s(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    rid, iid = _seed_review_with_issue(pid, pending_fix=None)
    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/accept")
    assert resp.status_code == 409


def test_fix_reject_clears_pending_ledger_rejected(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    pending = {"block_id": "b1", "start": 0, "end": 5, "matched_text": "walke",
               "new_text": "x", "job_id": "j", "ledger_entry_id": "led-fix"}
    db.db.ledger_entries.insert_one({"_id": "led-fix", "outcome_events": [], "outcome": None})
    rid, iid = _seed_review_with_issue(pid, pending_fix=pending)

    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/reject")
    assert resp.status_code == 200
    assert review_service.get_issue(iid).get("pending_fix") is None
    entry = db.db.ledger_entries.find_one({"_id": "led-fix"})
    assert entry["outcome_events"][0]["action"] == "rejected"


# ---------------------------------------------------------------------------
# Issue state machine (fix round: C1/I1/I2/I3)
# ---------------------------------------------------------------------------


def test_accept_409s_on_dismissed_issue(test_client, local_mode, mock_db):
    """dismiss-then-accept must not rewrite the manuscript from a dismissed
    issue: accept requires state == open."""
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    pending = {
        "block_id": "b1", "start": start, "end": start + len("walked slowly"),
        "matched_text": "walked slowly", "new_text": "strode",
        "job_id": "job-fix", "ledger_entry_id": None,
    }
    rid, iid = _seed_review_with_issue(pid, pending_fix=pending, state="dismissed")

    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/accept")
    assert resp.status_code == 409
    # the manuscript was NOT rewritten
    doc = db.db.documents.find_one({"project_id": pid, "kind": "manuscript"})
    assert doc["blocks"][0]["text"] == BLOCK_TEXT


def test_accept_clears_pending_fix(test_client, local_mode, mock_db):
    """An applied issue must not carry a live-looking fix."""
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    pending = {
        "block_id": "b1", "start": start, "end": start + len("walked slowly"),
        "matched_text": "walked slowly", "new_text": "strode",
        "job_id": "job-fix", "ledger_entry_id": None,
    }
    rid, iid = _seed_review_with_issue(pid, pending_fix=pending)

    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/accept")
    assert resp.status_code == 200
    issue = review_service.get_issue(iid)
    assert issue["state"] == "applied"
    assert issue.get("pending_fix") is None


def test_reject_claims_atomically_no_pending_left(test_client, local_mode, mock_db):
    """Reject claims the pending fix with an atomic find_one_and_update: the
    second reject finds nothing to claim and 409s without a duplicate ledger
    event (closes the accept-racing-reject TOCTOU from reject's side)."""
    pid = _make_project(test_client, mock_db)
    pending = {"block_id": "b1", "start": 0, "end": 5, "matched_text": "walke",
               "new_text": "x", "job_id": "j", "ledger_entry_id": "led-fix"}
    db.db.ledger_entries.insert_one({"_id": "led-fix", "outcome_events": [], "outcome": None})
    rid, iid = _seed_review_with_issue(pid, pending_fix=pending)

    first = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/reject")
    assert first.status_code == 200
    second = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/reject")
    assert second.status_code == 409

    assert review_service.get_issue(iid).get("pending_fix") is None
    entry = db.db.ledger_entries.find_one({"_id": "led-fix"})
    assert len(entry["outcome_events"]) == 1  # exactly one rejected event


def test_accept_and_reject_cannot_both_win_the_same_fix(test_client, local_mode, mock_db, monkeypatch):
    """TOCTOU race (reject side is atomic; accept side was NOT): accept reads
    pending_fix, a concurrent reject claims (clears) it, then accept applies its
    stale copy — a REJECTED fix lands AND both a 'rejected' and an 'accepted'
    outcome are logged. accept must claim the fix atomically (parity with
    reject) so exactly one of the two callers can act on it."""
    from app.services import document_service

    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "writer", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    pending = {
        "block_id": "b1", "start": start, "end": start + len("walked slowly"),
        "matched_text": "walked slowly", "new_text": "strode",
        "job_id": "job-fix", "ledger_entry_id": "led-fix",
    }
    db.db.ledger_entries.insert_one({"_id": "led-fix", "outcome_events": [], "outcome": None})
    rid, iid = _seed_review_with_issue(pid, pending_fix=pending)

    race = {}
    real_apply_span = document_service.apply_span

    def racing_apply_span(*args, **kwargs):
        # Simulate a concurrent reject landing between accept's read of the issue
        # and its manuscript write: reject atomically claims (clears) the fix.
        race["reject_claimed"] = review_service.claim_pending_fix(iid) is not None
        return real_apply_span(*args, **kwargs)

    monkeypatch.setattr(document_service, "apply_span", racing_apply_span)

    test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix/accept")

    # FIXED: accept claims the fix BEFORE writing, so the concurrent reject finds
    # nothing left to claim. BUGGY: accept held a stale copy, so reject stole the
    # fix out from under it and BOTH callers acted on the same drafted fix.
    assert race["reject_claimed"] is False


def test_fix_generate_409s_on_non_open_issue(test_client, local_mode, mock_db):
    """No fix job for a dismissed/applied issue — a late job must never
    resurrect a pending_fix on a closed issue."""
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "ai_draft", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    anchor = IssueAnchor(block_id="b1", start=start, end=start + len("walked slowly"),
                         matched_text="walked slowly")
    rid, iid = _seed_review_with_issue(pid, anchor=anchor, state="dismissed")

    jobs_before = db.db.jobs.count_documents({})
    resp = test_client.post(f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix", json={})
    assert resp.status_code == 409
    assert db.db.jobs.count_documents({}) == jobs_before  # never submitted


def test_auto_apply_blocked_records_note_keeps_pending_job_done(
    test_client, local_mode, mock_db, monkeypatch
):
    """The honest race path: auto_apply validated OK at request time, but the
    write rule rejects at completion (the writer claimed the block meanwhile).
    The job must NOT crash: it records a thread note, keeps the pending fix for
    manual accept, and emits a warning event."""
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, [{"id": "b1", "type": "paragraph", "origin": "ai_draft", "text": BLOCK_TEXT}])
    start = BLOCK_TEXT.index("walked slowly")
    anchor = IssueAnchor(block_id="b1", start=start, end=start + len("walked slowly"),
                         matched_text="walked slowly")
    rid, iid = _seed_review_with_issue(pid, anchor=anchor)

    sonnet = FakeProvider([FakeResp(content=json.dumps({"new_text": "strode"}))])
    install_pipeline_provider(monkeypatch, {"sonnet": sonnet})

    # Simulate the claim landing between request validation and job completion:
    # the service-level write rule rejects the unaccepted AI write.
    from app.services import document_service

    def raise_write_rule(*args, **kwargs):
        raise document_service.WriteRuleViolation("writer claimed block b1")
    monkeypatch.setattr(review_pipeline.document_service, "apply_span", raise_write_rule)

    resp = test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/{iid}/fix", json={"auto_apply": True}
    )
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    from app.services.job_service import get_events, get_job
    assert wait_for(lambda: get_job(job_id)["status"] in ("done", "failed"))
    assert get_job(job_id)["status"] == "done"  # the job did not crash

    issue = review_service.get_issue(iid)
    assert issue.get("pending_fix") is not None                # kept for manual accept
    assert issue["pending_fix"]["new_text"] == "strode"
    assert issue["state"] == "open"                            # NOT applied
    notes = [m for m in issue.get("thread", []) if m.get("kind") == "auto_apply_blocked"]
    assert len(notes) == 1
    warnings = [e for e in get_events(job_id) if e["kind"] == "warning"]
    assert warnings and "message" in warnings[0]["data"]


# ---------------------------------------------------------------------------
# Rules lookup + 404s
# ---------------------------------------------------------------------------


def test_rules_router_returns_exact_text_404_unknown(test_client, local_mode, mock_db):
    _make_project(test_client, mock_db)
    result = db.db.editorial_rules.insert_one({
        "rule": "Never open on weather.",
        "dimension": "craft",
        "rule_type": "positive_guidance",
        "scope": {"level": "universal"},
        "active": True,
    })
    rid = str(result.inserted_id)

    resp = test_client.get(f"/rules/{rid}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["rule"] == "Never open on weather."
    assert body["id"] == rid and "_id" not in body

    # unknown (valid-shaped) id -> 404
    assert test_client.get(f"/rules/{ObjectId()}").status_code == 404


def test_unknown_ids_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    # unknown review
    assert test_client.get(f"/projects/{pid}/reviews/nope").status_code == 404
    # unknown project
    missing = str(ObjectId())
    assert test_client.get(f"/projects/{missing}/reviews").status_code == 404
    # unknown issue under a real review
    rid, _ = _seed_review_with_issue(pid, pending_fix=None)
    assert test_client.post(
        f"/projects/{pid}/reviews/{rid}/issues/nope/dismiss", json={}
    ).status_code == 404
