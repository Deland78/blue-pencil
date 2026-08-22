"""Tests for the canon router (Phase 3, Task 9 — canon-system plan §4 C7, §8).

The HTTP surface under ``/projects/{project_id}/canon``: browse approved canon
grouped by entity, the review queue (with dedupe-hint resolution + supersede
dead-end surfacing), the queue decisions (approve / reject / edit), ask-the-canon
with validated citations, and the writer-held fact controls (GW 3.4).

TestClient + mongomock fixtures from conftest, local-profile mode so no auth
headers are needed (mirrors test_reviews_router.py). The provider factory is
monkeypatched everywhere a synchronous AI call could happen (ask / check) — no
unit test makes a billed call.
"""

import json

import pytest
from bson import ObjectId

from app.core.config import settings
from app.core.database import db
from app.models.canon import EntityType
from app.services import canon_service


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


# --- fakes -------------------------------------------------------------------


class FakeResp:
    def __init__(self, content="", is_error=False):
        self.content = content
        self.is_error = is_error
        self.deltas = []


class FakeProvider:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.calls = []

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, allowed_tools=None, max_turns=None):
        self.calls.append({"prompt": prompt, "workflow": workflow})
        return self.scripts.pop(0) if self.scripts else FakeResp(content="{}")


def install_ask_provider(monkeypatch, provider):
    monkeypatch.setattr(
        canon_service, "get_provider",
        lambda model="haiku", effort="low", timeout=600: provider,
    )


# --- seed helpers ------------------------------------------------------------


def _approve(pid, etype, text, **kw):
    """Land an APPROVED fact directly (migration path) for browse/ask seeding."""
    return canon_service._import_approved(pid, etype, text, **kw)


def _propose(pid, etype, text, **kw):
    return canon_service.propose_fact(pid, etype, text, **kw)


# ---------------------------------------------------------------------------
# Browse
# ---------------------------------------------------------------------------


def test_get_canon_grouped(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _approve(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    _approve(pid, EntityType.CHARACTER, "Mina lives in Vancouver.", entity_name="Mina")
    _approve(pid, EntityType.LOCATION, "The lab is underground.", entity_name="The Lab")

    resp = test_client.get(f"/projects/{pid}/canon")
    assert resp.status_code == 200
    body = resp.json()
    assert body["approved_count"] == 3
    groups = {g["entity_name"]: g for g in body["groups"]}
    assert set(groups) == {"Mina", "The Lab"}
    mina = groups["Mina"]
    assert len(mina["facts"]) == 2
    # prose, not JSON on screen (phase criterion)
    assert mina["facts"][0]["text"] == "Mina has green eyes."
    assert not mina["facts"][0]["text"].startswith("{")


# ---------------------------------------------------------------------------
# Queue browse (dedupe-hint + supersede dead-end)
# ---------------------------------------------------------------------------


def test_queue_items_carry_quote_verified_and_resolved_dedupe_hint(
    test_client, local_mode, mock_db
):
    pid = _make_project(test_client, mock_db)
    approved = _approve(pid, EntityType.CHARACTER, "Mina has green eyes.",
                        entity_name="Mina")
    # a near-identical proposed fact for the same entity -> dedupe_hint set
    prop = _propose(pid, EntityType.CHARACTER, "Mina has green eyes.",
                    entity_name="Mina", quote_verified=False)

    resp = test_client.get(f"/projects/{pid}/canon/queue")
    assert resp.status_code == 200
    items = {i["id"]: i for i in resp.json()["items"]}
    item = items[prop["id"]]
    assert item["quote_verified"] is False           # passthrough
    assert item["dedupe_hint"] == approved["id"]      # raw id retained
    # the resolved hint carries the hinted fact's entity NAME (Task 10 UX)
    assert item["dedupe_hint_fact"]["entity_name"] == "Mina"
    assert item["dedupe_hint_fact"]["fact_id"] == approved["id"]
    assert item["dedupe_hint_fact"]["text"]           # snippet present


def test_queue_surfaces_supersede_deadend_blocked_reason(
    test_client, local_mode, mock_db
):
    """A no-longer-approved supersede target dead-ends its queued edit: the
    queue item must carry a blocked_reason so the UI can explain + offer
    reject. (Reachable state: the approved target was manually retired while
    its edit sat in the queue — edits of PROPOSED facts are now in-place and
    never create a supersede chain.)"""
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    canon_service.approve_fact(a["id"])
    b = canon_service.edit_fact(a["id"], "Mina has grey eyes.")   # proposed, supersedes a
    canon_service.retire_fact(a["id"])                            # a -> retired (no successor)

    resp = test_client.get(f"/projects/{pid}/canon/queue")
    assert resp.status_code == 200
    item = {i["id"]: i for i in resp.json()["items"]}[b["id"]]
    assert item["blocked_reason"]
    assert "retired" in item["blocked_reason"].lower()


def test_crash_retry_selfheal_state_not_blocked_and_approve_heals(
    test_client, local_mode, mock_db
):
    """The Task-2 interim crash state (retire-first ordering): A already retired
    with superseded_by=B, B still proposed. This is NOT a dead-end — approve_fact
    explicitly allows the retry to heal it. The queue must not label it blocked
    (a writer following 'reject and re-propose' would orphan A permanently), and
    approve must succeed."""
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    canon_service.approve_fact(a["id"])
    b = canon_service.edit_fact(a["id"], "Mina has grey eyes.")   # proposed, supersedes a
    # simulate the crash window: the retire leg landed, the approve leg did not
    db.db.canon_facts.update_one(
        {"id": a["id"]},
        {"$set": {"status": "retired", "superseded_by": b["id"]}},
    )

    resp = test_client.get(f"/projects/{pid}/canon/queue")
    assert resp.status_code == 200
    item = {i["id"]: i for i in resp.json()["items"]}[b["id"]]
    assert item["blocked_reason"] is None   # self-heal state, not a dead-end

    heal = test_client.post(f"/projects/{pid}/canon/queue/{b['id']}/approve")
    assert heal.status_code == 200          # the retry heals
    assert heal.json()["status"] == "approved"


# ---------------------------------------------------------------------------
# Queue decisions
# ---------------------------------------------------------------------------


def test_queue_endpoints_approve_edit_reject(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    f1 = _propose(pid, EntityType.CHARACTER, "Mina is a hacker.", entity_name="Mina")
    f2 = _propose(pid, EntityType.WORLD_RULE, "The switch is irreversible.")
    f3 = _propose(pid, EntityType.OBJECT, "The key is brass.")

    r = test_client.post(f"/projects/{pid}/canon/queue/{f1['id']}/approve")
    assert r.status_code == 200
    assert r.json()["status"] == "approved"
    assert r.json()["decided_at"] is not None

    r = test_client.post(
        f"/projects/{pid}/canon/queue/{f2['id']}/edit",
        json={"text": "The switch is fully irreversible.", "importance": "critical"},
    )
    assert r.status_code == 200
    nb = r.json()
    # in-place correction of a queued proposal: same card, no supersede chain
    assert nb["status"] == "proposed"
    assert nb["id"] == f2["id"]
    assert nb["supersedes"] is None
    assert nb["text"] == "The switch is fully irreversible."
    assert nb["importance"] == "critical"

    r = test_client.post(
        f"/projects/{pid}/canon/queue/{f3['id']}/reject", json={"reason": "off-canon"}
    )
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"


def test_edit_proposed_in_queue_then_approve_same_card_200(
    test_client, local_mode, mock_db
):
    """The end-to-end queue correction that was broken: edit a QUEUED fact
    (in-place — same card id, no second queue item), then approve that SAME
    card id -> 200 approved."""
    pid = _make_project(test_client, mock_db)
    f = _propose(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")

    r = test_client.post(
        f"/projects/{pid}/canon/queue/{f['id']}/edit",
        json={"text": "Mina has grey eyes."},
    )
    assert r.status_code == 200
    edited = r.json()
    assert edited["id"] == f["id"]              # same card, corrected in place
    assert edited["status"] == "proposed"
    assert edited["supersedes"] is None
    assert edited["text"] == "Mina has grey eyes."

    # queue holds exactly one card, unblocked
    q = test_client.get(f"/projects/{pid}/canon/queue")
    items = q.json()["items"]
    assert [i["id"] for i in items] == [f["id"]]
    assert items[0]["blocked_reason"] is None

    # approving the SAME card id succeeds
    a = test_client.post(f"/projects/{pid}/canon/queue/{f['id']}/approve")
    assert a.status_code == 200
    assert a.json()["status"] == "approved"
    assert a.json()["text"] == "Mina has grey eyes."


def test_reject_replacement_of_retired_fact_409(test_client, local_mode, mock_db):
    """Rejecting the proposed replacement of an already-retired fact (the
    crash-retry interim) would orphan the retired fact — must 409 with a clear
    reason, and the proposal must stay approvable."""
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    canon_service.approve_fact(a["id"])
    b = canon_service.edit_fact(a["id"], "Mina has grey eyes.")  # supersedes a
    # crash window: retire leg landed, approve leg did not
    db.db.canon_facts.update_one(
        {"id": a["id"]},
        {"$set": {"status": "retired", "superseded_by": b["id"]}},
    )

    r = test_client.post(f"/projects/{pid}/canon/queue/{b['id']}/reject", json={})
    assert r.status_code == 409
    assert "retired" in r.json()["detail"].lower()
    assert canon_service.get_fact(b["id"])["status"] == "proposed"

    # the advertised escape still works
    heal = test_client.post(f"/projects/{pid}/canon/queue/{b['id']}/approve")
    assert heal.status_code == 200


def test_reject_with_reason_persisted(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.OBJECT, "The key is brass.")
    r = test_client.post(
        f"/projects/{pid}/canon/queue/{a['id']}/reject", json={"reason": "duplicate"}
    )
    assert r.status_code == 200
    stored = canon_service.get_fact(a["id"])
    assert stored["status"] == "rejected"
    assert stored["rejection_reason"] == "duplicate"


def test_double_approve_returns_409_not_500(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.OBJECT, "The key is brass.")
    first = test_client.post(f"/projects/{pid}/canon/queue/{a['id']}/approve")
    assert first.status_code == 200
    second = test_client.post(f"/projects/{pid}/canon/queue/{a['id']}/approve")
    assert second.status_code == 409
    assert "approved" in second.json()["detail"].lower()


def test_approve_missing_fact_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/canon/queue/no-such-fact/approve")
    assert resp.status_code == 404


def test_approve_deadend_when_supersede_target_retired_409(
    test_client, local_mode, mock_db
):
    """The un-approvable edit: its supersede target was manually retired (no
    successor) while the edit sat in the queue. Approve must 409 with a reason
    naming the dead-end, never a 500 or a silent success."""
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    canon_service.approve_fact(a["id"])
    b = canon_service.edit_fact(a["id"], "Mina has grey eyes.")
    canon_service.retire_fact(a["id"])

    resp = test_client.post(f"/projects/{pid}/canon/queue/{b['id']}/approve")
    assert resp.status_code == 409
    assert "retired" in resp.json()["detail"].lower()
    # and the fact is still proposed (nothing silently mutated)
    assert canon_service.get_fact(b["id"])["status"] == "proposed"


def test_edit_closed_history_target_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.OBJECT, "The key is brass.")
    canon_service.reject_fact(a["id"])   # a -> rejected (closed history)
    resp = test_client.post(
        f"/projects/{pid}/canon/queue/{a['id']}/edit", json={"text": "The key is iron."}
    )
    assert resp.status_code == 409
    assert "closed history" in resp.json()["detail"].lower() or "rejected" in resp.json()["detail"].lower()


def test_edit_empty_text_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.OBJECT, "The key is brass.")
    resp = test_client.post(
        f"/projects/{pid}/canon/queue/{a['id']}/edit", json={"text": "   "}
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Writer-held fact controls — POST/PUT/retire under /canon/facts (GW 3.4 §4.3)
# ---------------------------------------------------------------------------


def test_create_fact_born_approved_and_in_book(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    r = test_client.post(f"/projects/{pid}/canon/facts", json={
        "text": "Mina has green eyes.", "entity_type": "character",
        "entity_name": "Mina", "importance": "critical",
    })
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "approved"
    assert body["source"]["kind"] == "manual"
    assert body["importance"] == "critical"
    assert body["dedupe_hint_fact"] is None          # nothing similar yet
    # in the Book immediately (no queue card)
    grouped = test_client.get(f"/projects/{pid}/canon").json()
    assert grouped["approved_count"] == 1


def test_create_fact_returns_resolved_dedupe_hint(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    _approve(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    r = test_client.post(f"/projects/{pid}/canon/facts", json={
        "text": "Mina has bright green eyes.", "entity_type": "character",
        "entity_name": "Mina",
    })
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "approved"              # never blocked by the hint
    hint = body["dedupe_hint_fact"]
    assert hint["entity_name"] == "Mina"
    assert hint["text"]                              # snippet present


def test_create_fact_422_matrix(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    # blank text
    assert test_client.post(f"/projects/{pid}/canon/facts",
                            json={"text": "   ", "entity_type": "character"}
                            ).status_code == 422
    # JSON-blob text
    assert test_client.post(f"/projects/{pid}/canon/facts",
                            json={"text": '{"k": "v"}', "entity_type": "character"}
                            ).status_code == 422
    # invalid entity_type
    assert test_client.post(f"/projects/{pid}/canon/facts",
                            json={"text": "x", "entity_type": "wizard"}
                            ).status_code == 422
    # invalid importance
    assert test_client.post(f"/projects/{pid}/canon/facts",
                            json={"text": "x", "entity_type": "character",
                                  "importance": "huge"}).status_code == 422


def test_create_fact_unknown_project_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())
    r = test_client.post(f"/projects/{missing}/canon/facts",
                         json={"text": "x", "entity_type": "character"})
    assert r.status_code == 404


def test_edit_fact_returns_approved_successor(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    r = test_client.put(f"/projects/{pid}/canon/facts/{a['id']}",
                        json={"text": "Mina has gray eyes."})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "approved"
    assert body["supersedes"] == a["id"]
    assert body["text"] == "Mina has gray eyes."
    assert canon_service.get_fact(a["id"])["status"] == "retired"


def test_edit_fact_unknown_and_cross_project_404(test_client, local_mode, mock_db):
    pid_a = _make_project(test_client, mock_db)
    pid_b = _make_project(test_client, mock_db)
    b_fact = _approve(pid_b, EntityType.OBJECT, "The key is brass.")
    assert test_client.put(f"/projects/{pid_a}/canon/facts/no-such",
                           json={"text": "x"}).status_code == 404
    r = test_client.put(f"/projects/{pid_a}/canon/facts/{b_fact['id']}",
                        json={"text": "The key is iron."})
    assert r.status_code == 404
    assert canon_service.get_fact(b_fact["id"])["text"] == "The key is brass."  # untouched


def test_edit_fact_closed_history_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.OBJECT, "The key is brass.")
    canon_service.reject_fact(a["id"])   # rejected → closed history
    r = test_client.put(f"/projects/{pid}/canon/facts/{a['id']}",
                        json={"text": "The key is iron."})
    assert r.status_code == 409
    assert "rejected" in r.json()["detail"].lower()


def test_edit_fact_proposed_target_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    p = _propose(pid, EntityType.OBJECT, "The key is brass.")
    r = test_client.put(f"/projects/{pid}/canon/facts/{p['id']}",
                        json={"text": "The key is iron."})
    assert r.status_code == 409
    assert "queue" in r.json()["detail"].lower()   # "edit it in the review queue"
    assert canon_service.get_fact(p["id"])["status"] == "proposed"   # untouched


def test_edit_fact_blank_text_422(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.OBJECT, "The key is brass.")
    r = test_client.put(f"/projects/{pid}/canon/facts/{a['id']}", json={"text": "   "})
    assert r.status_code == 422


def test_edit_fact_lost_race_409_carries_queued_fact_id(
    test_client, local_mode, mock_db, monkeypatch
):
    """A lost supersede race (approve_fact refuses) downgrades the one-step edit
    to a queue card: 409, the detail points at the queue, and the body carries
    queued_fact_id as an honest pointer (spec §7). The proposal is left standing
    — never auto-rejected — and the original is untouched."""
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    monkeypatch.setattr(canon_service, "approve_fact", lambda fid: None)
    r = test_client.put(f"/projects/{pid}/canon/facts/{a['id']}",
                        json={"text": "Mina has gray eyes."})
    assert r.status_code == 409
    body = r.json()
    qid = body["queued_fact_id"]
    assert qid
    assert "queue" in body["detail"].lower()
    queued = canon_service.get_fact(qid)
    assert queued["status"] == "proposed" and queued["supersedes"] == a["id"]
    assert canon_service.get_fact(a["id"])["status"] == "approved"   # left standing


def test_retire_fact_returns_retired_and_leaves_book(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.OBJECT, "The key is brass.")
    r = test_client.post(f"/projects/{pid}/canon/facts/{a['id']}/retire")
    assert r.status_code == 200
    assert r.json()["status"] == "retired"
    assert test_client.get(f"/projects/{pid}/canon").json()["approved_count"] == 0


def test_retire_fact_unknown_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    r = test_client.post(f"/projects/{pid}/canon/facts/no-such/retire")
    assert r.status_code == 404


def test_retire_fact_double_retire_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.OBJECT, "The key is brass.")
    assert test_client.post(
        f"/projects/{pid}/canon/facts/{a['id']}/retire").status_code == 200
    r = test_client.post(f"/projects/{pid}/canon/facts/{a['id']}/retire")
    assert r.status_code == 409
    assert "already retired" in r.json()["detail"].lower()


def test_retire_fact_proposed_target_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    p = _propose(pid, EntityType.OBJECT, "The key is brass.")
    r = test_client.post(f"/projects/{pid}/canon/facts/{p['id']}/retire")
    assert r.status_code == 409
    detail = r.json()["detail"].lower()
    assert "not approved" in detail and "proposed" in detail


def test_edit_fact_json_blob_422(test_client, local_mode, mock_db):
    """Input validation is a 422 on BOTH writers: the blob ValueError must not
    fall into the PUT handler's 409 state-refusal mapping (matrix consistency
    with POST /facts)."""
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.OBJECT, "The key is brass.")
    r = test_client.put(f"/projects/{pid}/canon/facts/{a['id']}",
                        json={"text": '{"k": "v"}'})
    assert r.status_code == 422
    assert canon_service.get_fact(a["id"])["status"] == "approved"   # untouched


def test_queue_edit_json_blob_422(test_client, local_mode, mock_db):
    """Same rule on the queue-edit writer: blob text is bad input (422), not a
    state conflict (409)."""
    pid = _make_project(test_client, mock_db)
    p = _propose(pid, EntityType.OBJECT, "The key is brass.")
    r = test_client.post(f"/projects/{pid}/canon/queue/{p['id']}/edit",
                         json={"text": '{"k": "v"}'})
    assert r.status_code == 422


def test_edit_fact_response_resolves_dedupe_hint(test_client, local_mode, mock_db):
    """The PUT success body resolves dedupe_hint into dedupe_hint_fact (entity
    name + snippet), same as POST /facts and GET /queue — §8: a type-fallback
    hint can point at a different entity, so the NAME must be surfaced."""
    pid = _make_project(test_client, mock_db)
    other = canon_service.create_manual_fact(
        pid, EntityType.CHARACTER, "Mina has bright green eyes.",
        entity_name="Mina")
    a = canon_service.create_manual_fact(
        pid, EntityType.CHARACTER, "Mina wears a red coat.", entity_name="Mina")
    r = test_client.put(f"/projects/{pid}/canon/facts/{a['id']}",
                        json={"text": "Mina has bright green eyes indeed."})
    assert r.status_code == 200
    body = r.json()
    assert body["dedupe_hint"] == other["id"]
    hint = body["dedupe_hint_fact"]
    assert hint["entity_name"] == "Mina"
    assert hint["text"]                              # snippet present


def test_edit_fact_retired_target_409_writer_message(test_client, local_mode, mock_db):
    """The refusal detail is a hand-authored domain message: no internal
    function name, and no proposed-fact/queue rationale for a RETIRED fact."""
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.OBJECT, "The key is brass.")
    canon_service.retire_fact(a["id"])
    r = test_client.put(f"/projects/{pid}/canon/facts/{a['id']}",
                        json={"text": "The key is iron."})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "edit_approved_fact" not in detail        # no function-name leak
    assert "retired" in detail.lower()
    assert "queue" not in detail.lower()             # wrong rationale for retired


def test_edit_fact_lost_race_rejected_successor_409_is_honest(
    test_client, local_mode, mock_db, monkeypatch
):
    """If a concurrent decide already settled the successor (e.g. a queue reject
    won the race), the 409 must NOT claim the text is 'waiting in the review
    queue' nor carry queued_fact_id pointing at a non-queued card."""
    pid = _make_project(test_client, mock_db)
    _approve(pid, EntityType.CHARACTER, "Mina has green eyes.", entity_name="Mina")
    monkeypatch.setattr(
        canon_service, "edit_approved_fact",
        lambda fid, text, **kw: {"id": "s1", "status": "rejected"},
    )
    # the guard read still runs against the real db, so use a real fact id
    a = canon_service.list_approved(pid)[0]
    r = test_client.put(
        f"/projects/{pid}/canon/facts/{a['id']}", json={"text": "x"})
    assert r.status_code == 409
    body = r.json()
    assert "queued_fact_id" not in body
    assert "queue" not in body["detail"].lower()
    assert "rejected" in body["detail"].lower()


def test_retire_fact_concurrent_approve_409_says_retry(
    test_client, local_mode, mock_db, monkeypatch
):
    """A refused retire whose re-read sees APPROVED is a concurrent change (the
    approve landed between the conditional write and the re-read) — the 409 must
    say retry, never the self-contradictory 'not approved (it is approved)'."""
    pid = _make_project(test_client, mock_db)
    a = _approve(pid, EntityType.OBJECT, "The key is brass.")
    monkeypatch.setattr(canon_service, "retire_fact", lambda fid: None)
    r = test_client.post(f"/projects/{pid}/canon/facts/{a['id']}/retire")
    assert r.status_code == 409
    detail = r.json()["detail"].lower()
    assert "retry" in detail
    assert "not approved" not in detail


# ---------------------------------------------------------------------------
# Ask
# ---------------------------------------------------------------------------


def test_ask_endpoint_returns_citations(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    fact = _approve(pid, EntityType.CHARACTER, "Mina lives in Vancouver.",
                    entity_name="Mina")
    answer_json = json.dumps({
        "answer": f"Mina lives in Vancouver [fact:{fact['id']}].",
        "cited_fact_ids": [fact["id"]],
        "in_canon": True,
    })
    provider = FakeProvider([FakeResp(content=answer_json)])
    install_ask_provider(monkeypatch, provider)

    resp = test_client.post(
        f"/projects/{pid}/canon/ask", json={"question": "Where does Mina live?"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["in_canon"] is True
    assert body["cited_fact_ids"] == [fact["id"]]
    assert "Vancouver" in body["answer"]
    assert len(provider.calls) == 1


def test_ask_empty_question_422_and_provider_not_called(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    _approve(pid, EntityType.CHARACTER, "Mina lives in Vancouver.", entity_name="Mina")
    provider = FakeProvider([FakeResp(content="{}")])
    install_ask_provider(monkeypatch, provider)

    resp = test_client.post(f"/projects/{pid}/canon/ask", json={"question": "   "})
    assert resp.status_code == 422
    assert provider.calls == []   # a blank question must never bill


def test_ask_provider_error_502(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    _approve(pid, EntityType.CHARACTER, "Mina lives in Vancouver.", entity_name="Mina")
    provider = FakeProvider([FakeResp(content="boom", is_error=True)])
    install_ask_provider(monkeypatch, provider)

    resp = test_client.post(
        f"/projects/{pid}/canon/ask", json={"question": "Where does Mina live?"}
    )
    assert resp.status_code == 502


# ---------------------------------------------------------------------------
# Provider-error sanitization (Phase 6, P1 kill-list)
# ---------------------------------------------------------------------------


# Substrings that must NEVER reach the UI in an error detail.
_LEAK_BLOCKLIST = (
    "Anthropic", "anthropic", "Traceback", "SDK error",
    "claude-opus", "claude-sonnet", "claude-haiku", "claude-",
    "/app/", "C:\\", "\\",
)


def _assert_leak_free(text):
    assert isinstance(text, str) and text.strip()
    for needle in _LEAK_BLOCKLIST:
        assert needle not in text, f"leaked {needle!r} in: {text!r}"


# The exact content the SDK provider puts in a failed ClaudeCliResponse.
_SDK_FAIL = "Anthropic SDK error: 529 overloaded_error: Overloaded"


def test_ask_provider_error_detail_is_leak_free(
    test_client, local_mode, mock_db, monkeypatch
):
    """A failed provider (is_error) makes ask_canon raise a RuntimeError whose
    message embeds the raw SDK string; the 502 detail must be a human sentence
    that leaks none of it (P1 boundary 1)."""
    pid = _make_project(test_client, mock_db)
    _approve(pid, EntityType.CHARACTER, "Mina lives in Vancouver.", entity_name="Mina")
    provider = FakeProvider([FakeResp(content=_SDK_FAIL, is_error=True)])
    install_ask_provider(monkeypatch, provider)

    resp = test_client.post(
        f"/projects/{pid}/canon/ask", json={"question": "Where does Mina live?"}
    )
    assert resp.status_code == 502           # status preserved
    _assert_leak_free(resp.json()["detail"])


def test_edit_closed_history_domain_message_preserved(
    test_client, local_mode, mock_db
):
    """PRESERVE: the hand-authored domain 409 (a rejected fact's closed history)
    is NOT genericized by the sanitizer — it names the real state so the UI can
    explain it."""
    pid = _make_project(test_client, mock_db)
    a = _propose(pid, EntityType.OBJECT, "The key is brass.")
    canon_service.reject_fact(a["id"])
    resp = test_client.post(
        f"/projects/{pid}/canon/queue/{a['id']}/edit", json={"text": "The key is iron."}
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"].lower()
    # the specific state leaks through by design (it is domain info, not a raw
    # provider string): "rejected" / "closed history" must survive verbatim.
    assert "rejected" in detail or "closed history" in detail


# ---------------------------------------------------------------------------
# Project scoping
# ---------------------------------------------------------------------------


def test_unknown_project_404(test_client, local_mode, mock_db):
    missing = str(ObjectId())
    assert test_client.get(f"/projects/{missing}/canon").status_code == 404
    assert test_client.get(f"/projects/{missing}/canon/queue").status_code == 404


def test_per_fact_endpoints_reject_cross_project_fact_404(
    test_client, local_mode, mock_db
):
    """Bug 5: _project_or_404 authorizes the URL's project, but the per-fact
    endpoints queried the fact by GLOBAL id only. A fact from project B must not
    be approvable / rejectable / editable via project A's URL — 404, untouched.
    (Both projects are owned by the local user, so auth alone doesn't stop it —
    the fact must be confirmed to belong to the path project.)"""
    pid_a = _make_project(test_client, mock_db)
    pid_b = _make_project(test_client, mock_db)
    f1 = _propose(pid_b, EntityType.OBJECT, "The key is brass.")
    f2 = _propose(pid_b, EntityType.OBJECT, "The door is oak.")
    f3 = _propose(pid_b, EntityType.OBJECT, "The lamp is bronze.")

    # approve / reject / edit a project-B fact via project-A's URL -> 404
    r = test_client.post(f"/projects/{pid_a}/canon/queue/{f1['id']}/approve")
    assert r.status_code == 404
    r = test_client.post(
        f"/projects/{pid_a}/canon/queue/{f2['id']}/reject", json={})
    assert r.status_code == 404
    r = test_client.post(
        f"/projects/{pid_a}/canon/queue/{f3['id']}/edit", json={"text": "hacked"})
    assert r.status_code == 404

    # every fact is untouched under project B
    assert canon_service.get_fact(f1["id"])["status"] == "proposed"
    assert canon_service.get_fact(f2["id"])["status"] == "proposed"
    f3_after = canon_service.get_fact(f3["id"])
    assert f3_after["status"] == "proposed"
    assert f3_after["text"] == "The lamp is bronze."   # edit never applied


def test_same_project_fact_endpoints_still_work(test_client, local_mode, mock_db):
    """Regression guard for the scope check: a fact belonging to the URL's
    project is still approvable/editable/rejectable."""
    pid = _make_project(test_client, mock_db)
    f1 = _propose(pid, EntityType.OBJECT, "The key is brass.")
    f2 = _propose(pid, EntityType.OBJECT, "The door is oak.")

    r = test_client.post(f"/projects/{pid}/canon/queue/{f1['id']}/approve")
    assert r.status_code == 200
    r = test_client.post(
        f"/projects/{pid}/canon/queue/{f2['id']}/edit", json={"text": "The door is iron."})
    assert r.status_code == 200
    assert canon_service.get_fact(f2["id"])["text"] == "The door is iron."


# ---------------------------------------------------------------------------
# Crosscheck (GW 3.4 PR 2, §4.3): POST /canon/facts/{id}/crosscheck
# ---------------------------------------------------------------------------


class _XCheckSpy:
    """A submit_job double: records the submission, returns a fixed id, never
    runs the real target (no thread, no provider, no billed call)."""

    def __init__(self, job_id="job-xc-1"):
        self.job_id = job_id
        self.calls = []

    def __call__(self, job_type, target, project_id=None, params=None,
                 exclusive=False):
        self.calls.append({
            "job_type": job_type, "project_id": project_id,
            "params": params or {}, "exclusive": exclusive})
        return self.job_id


def test_crosscheck_queues_exclusive_job_returns_job_id(
        test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    fact = _approve(pid, EntityType.CHARACTER, "Mina has green eyes.",
                    entity_name="Mina")
    spy = _XCheckSpy()
    monkeypatch.setattr("app.routers.canon.submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/canon/facts/{fact['id']}/crosscheck")

    assert resp.status_code == 200
    assert resp.json() == {"job_id": "job-xc-1"}
    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call["job_type"] == "canon.crosscheck"
    assert call["project_id"] == pid
    assert call["exclusive"] is True                 # one crosscheck at a time
    assert call["params"]["fact_id"] == fact["id"]


def test_crosscheck_unknown_fact_404_no_job(
        test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    spy = _XCheckSpy()
    monkeypatch.setattr("app.routers.canon.submit_job", spy)

    resp = test_client.post(f"/projects/{pid}/canon/facts/nope/crosscheck")

    assert resp.status_code == 404
    assert spy.calls == []                           # never queued


def test_crosscheck_cross_project_fact_404(
        test_client, local_mode, mock_db, monkeypatch):
    """The per-fact id is global — a fact from another project can't be
    crosschecked via this project's URL (the cross-tenant guard)."""
    pid_a = _make_project(test_client, mock_db)
    pid_b = _make_project(test_client, mock_db)
    fact = _approve(pid_a, EntityType.CHARACTER, "Mina has green eyes.",
                    entity_name="Mina")
    spy = _XCheckSpy()
    monkeypatch.setattr("app.routers.canon.submit_job", spy)

    resp = test_client.post(f"/projects/{pid_b}/canon/facts/{fact['id']}/crosscheck")

    assert resp.status_code == 404
    assert spy.calls == []


def test_crosscheck_in_flight_409_notice_with_job_id(
        test_client, local_mode, mock_db, monkeypatch):
    """The exclusive one-active race → 409 carrying {message, job_id}. Fable pin:
    a plain notice, never an auto re-attach to the other fact's job."""
    from app.services.job_service import JobInFlightError

    pid = _make_project(test_client, mock_db)
    fact = _approve(pid, EntityType.CHARACTER, "Mina has green eyes.",
                    entity_name="Mina")

    def race(*a, **k):
        raise JobInFlightError("winner-job")
    monkeypatch.setattr("app.routers.canon.submit_job", race)

    resp = test_client.post(f"/projects/{pid}/canon/facts/{fact['id']}/crosscheck")

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["job_id"] == "winner-job"
    assert "message" in detail and detail["message"]
