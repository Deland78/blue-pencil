"""Tests for the voice anchors router (Phase 5, Task V5 — voice-studio plan §2).

The HTTP surface under ``/projects/{project_id}/voice``: list, manual add
(lands approved with a digest), the threshold-gated ``voice.propose`` job, and
the queue decisions (approve/reject/retire) + reorder — with the canon 404/409
refusal discipline and a 422 server twin on propose below the word threshold.

TestClient + mongomock from conftest, local-profile mode (no auth headers). The
provider factory is monkeypatched wherever a synchronous AI call could happen
(the manual-add digest) — no unit test makes a billed call. The propose job's
zero-bill guard (empty manuscript -> []) keeps its 202 test billing-free.
"""

import json
import time
import uuid

import pytest

from app.core.config import settings
from app.core.database import db
from app.models.voice import AnchorSource, AnchorStatus, VoiceAnchor
from app.services import voice_anchor_service


@pytest.fixture()
def local_mode():
    original_mode = settings.LOCAL_MODE
    original_username = settings.LOCAL_USERNAME
    settings.LOCAL_MODE = True
    settings.LOCAL_USERNAME = "local"
    yield
    settings.LOCAL_MODE = original_mode
    settings.LOCAL_USERNAME = original_username


@pytest.fixture()
def propose_threshold():
    """Restore VOICE_PROPOSE_THRESHOLD after a test tweaks it."""
    original = settings.VOICE_PROPOSE_THRESHOLD
    yield
    settings.VOICE_PROPOSE_THRESHOLD = original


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


class FakeProvider:
    def __init__(self, content="{}"):
        self.content = content
        self.calls = 0

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, allowed_tools=None, max_turns=None):
        self.calls += 1
        return FakeResp(content=self.content, ledger_entry_id="led-1")


def install_provider(monkeypatch, provider):
    monkeypatch.setattr(
        voice_anchor_service, "get_provider",
        lambda model="haiku", effort="high", timeout=600: provider,
    )


def _seed_manuscript(project_id, text="word " * 5):
    words = len(text.split())
    db.db.documents.insert_one({
        "_id": uuid.uuid4().hex,
        "project_id": project_id,
        "kind": "manuscript",
        "blocks": [{"id": "b1", "type": "paragraph", "text": text, "origin": "writer"}],
        "version_count": 1,
        "word_count": words,
    })


def _seed_anchor(project_id, status=AnchorStatus.PROPOSED, source=AnchorSource.PROPOSED,
                 order=0, ledger_entry_id=None):
    anchor = VoiceAnchor(
        project_id=project_id, text="The rain came sideways, and I let it.",
        digest="clipped", source=source, status=status, order=order,
        ledger_entry_id=ledger_entry_id,
    )
    db.db.voice_anchors.insert_one(anchor.model_dump())
    return anchor.id


# ---------------------------------------------------------------------------
# add + list
# ---------------------------------------------------------------------------


def test_add_manual_anchor_201(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    install_provider(monkeypatch, FakeProvider(json.dumps({"digest": "Terse, imagistic."})))

    resp = test_client.post(
        f"/projects/{pid}/voice", json={"text": "The rain came sideways."}
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == AnchorStatus.APPROVED.value
    assert body["source"] == AnchorSource.MANUAL.value
    assert body["text"] == "The rain came sideways."
    assert body["digest"] == "Terse, imagistic."
    # no raw ObjectId leaks
    assert "_id" not in body


def test_add_blank_text_422(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    provider = FakeProvider()
    install_provider(monkeypatch, provider)
    resp = test_client.post(f"/projects/{pid}/voice", json={"text": "   "})
    assert resp.status_code == 422
    assert provider.calls == 0  # never billed a blank


def test_list_anchors(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    install_provider(monkeypatch, FakeProvider(json.dumps({"digest": "d"})))
    test_client.post(f"/projects/{pid}/voice", json={"text": "One."})
    test_client.post(f"/projects/{pid}/voice", json={"text": "Two."})

    resp = test_client.get(f"/projects/{pid}/voice")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["anchors"]) == 2
    assert {a["text"] for a in body["anchors"]} == {"One.", "Two."}
    assert "can_propose" in body and "word_count" in body


# ---------------------------------------------------------------------------
# propose (threshold-gated job + server twin)
# ---------------------------------------------------------------------------


def test_propose_202_job(test_client, local_mode, mock_db, propose_threshold):
    pid = _make_project(test_client, mock_db)
    # Threshold 0 lets an empty manuscript pass; propose's zero-bill guard then
    # returns [] with no provider call — a 202 with no spend.
    settings.VOICE_PROPOSE_THRESHOLD = 0

    resp = test_client.post(f"/projects/{pid}/voice/propose")
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    assert job_id
    from app.services import job_service
    assert wait_for(
        lambda: (job_service.get_job(job_id) or {}).get("status") in job_service.TERMINAL_STATES
    )
    assert job_service.get_job(job_id)["status"] == "done"


def test_propose_below_threshold_422(test_client, local_mode, mock_db, propose_threshold,
                                     monkeypatch):
    pid = _make_project(test_client, mock_db)
    _seed_manuscript(pid, text="only a handful of words here")  # ~6 words
    settings.VOICE_PROPOSE_THRESHOLD = 2000

    # A sentinel provider proves zero-bill: it must never be constructed.
    def boom(*a, **k):
        raise AssertionError("propose below threshold must not bill")
    monkeypatch.setattr(voice_anchor_service, "get_provider", boom)

    resp = test_client.post(f"/projects/{pid}/voice/propose")
    assert resp.status_code == 422
    # no job submitted
    assert db.db.jobs.count_documents({"type": "voice.propose"}) == 0


# ---------------------------------------------------------------------------
# queue decisions
# ---------------------------------------------------------------------------


def test_approve_200(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    aid = _seed_anchor(pid, status=AnchorStatus.PROPOSED)
    resp = test_client.post(f"/projects/{pid}/voice/{aid}/approve")
    assert resp.status_code == 200
    assert resp.json()["status"] == AnchorStatus.APPROVED.value


def test_approve_nonproposed_409(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    aid = _seed_anchor(pid, status=AnchorStatus.APPROVED, source=AnchorSource.MANUAL)
    resp = test_client.post(f"/projects/{pid}/voice/{aid}/approve")
    assert resp.status_code == 409


def test_reject_200(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    aid = _seed_anchor(pid, status=AnchorStatus.PROPOSED)
    resp = test_client.post(f"/projects/{pid}/voice/{aid}/reject",
                            json={"reason": "not me"})
    assert resp.status_code == 200
    assert resp.json()["status"] == AnchorStatus.REJECTED.value


def test_retire_200(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    aid = _seed_anchor(pid, status=AnchorStatus.APPROVED, source=AnchorSource.MANUAL)
    resp = test_client.post(f"/projects/{pid}/voice/{aid}/retire")
    assert resp.status_code == 200
    assert resp.json()["status"] == AnchorStatus.RETIRED.value


def test_reorder_200(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    install_provider(monkeypatch, FakeProvider(json.dumps({"digest": "d"})))
    a1 = test_client.post(f"/projects/{pid}/voice", json={"text": "One."}).json()["id"]
    a2 = test_client.post(f"/projects/{pid}/voice", json={"text": "Two."}).json()["id"]

    resp = test_client.post(f"/projects/{pid}/voice/reorder",
                            json={"ordered_ids": [a2, a1]})
    assert resp.status_code == 200
    anchors = resp.json()["anchors"]
    assert [a["id"] for a in anchors] == [a2, a1]


def test_reorder_stale_set_409(test_client, local_mode, mock_db, monkeypatch):
    pid = _make_project(test_client, mock_db)
    install_provider(monkeypatch, FakeProvider(json.dumps({"digest": "d"})))
    a1 = test_client.post(f"/projects/{pid}/voice", json={"text": "One."}).json()["id"]
    resp = test_client.post(f"/projects/{pid}/voice/reorder",
                            json={"ordered_ids": [a1, "ghost"]})
    assert resp.status_code == 409


def test_unknown_anchor_404(test_client, local_mode, mock_db):
    pid = _make_project(test_client, mock_db)
    resp = test_client.post(f"/projects/{pid}/voice/does-not-exist/approve")
    assert resp.status_code == 404


def test_decision_scoped_to_project_cross_project_404(test_client, local_mode, mock_db):
    """N3: a queue decision authorizes the project in the URL (``_project_or_404``)
    but must also act ONLY on that project's anchor. A project-B anchor must NOT
    be transitionable through project-A's URL: approve/reject/retire/edit_digest
    all 404 across projects and leave the anchor untouched. Both projects are
    owned by the local user so ``_project_or_404`` passes for B — the 404 comes
    from the anchor scoping, not the project auth."""
    pid_a = _make_project(test_client, mock_db)
    pid_b = _make_project(test_client, mock_db)
    aid = _seed_anchor(pid_a, status=AnchorStatus.PROPOSED)

    # approve via B's URL -> 404, anchor still proposed under A (untouched)
    resp = test_client.post(f"/projects/{pid_b}/voice/{aid}/approve")
    assert resp.status_code == 404
    assert voice_anchor_service.get_anchor(aid)["status"] == AnchorStatus.PROPOSED.value

    # reject via B's URL -> 404, still proposed
    resp = test_client.post(f"/projects/{pid_b}/voice/{aid}/reject", json={"reason": "x"})
    assert resp.status_code == 404
    assert voice_anchor_service.get_anchor(aid)["status"] == AnchorStatus.PROPOSED.value

    # edit_digest via B's URL -> 404, digest untouched
    before_digest = voice_anchor_service.get_anchor(aid)["digest"]
    resp = test_client.patch(f"/projects/{pid_b}/voice/{aid}/digest", json={"digest": "hijacked"})
    assert resp.status_code == 404
    assert voice_anchor_service.get_anchor(aid)["digest"] == before_digest

    # the legitimate approve via A's own URL still works
    resp = test_client.post(f"/projects/{pid_a}/voice/{aid}/approve")
    assert resp.status_code == 200
    assert resp.json()["status"] == AnchorStatus.APPROVED.value

    # retire a genuinely-approved anchor across projects -> 404, still approved
    resp = test_client.post(f"/projects/{pid_b}/voice/{aid}/retire")
    assert resp.status_code == 404
    assert voice_anchor_service.get_anchor(aid)["status"] == AnchorStatus.APPROVED.value
