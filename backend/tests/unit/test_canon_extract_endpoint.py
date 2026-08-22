"""Tests for the canon-extract-from-text endpoint (GW3 P6 A4).

POST ``/projects/{project_id}/canon/extract`` queues a DEDICATED
``run_canon_extract`` background job over writer-selected text (#1 pull-facts) or
a concept section (#2 commit-section). No unit test runs the real target: the
``submit_job`` call is monkeypatched to a spy that records the submission and
returns a fixed id — so no thread, no provider, no billed call.

TestClient + mongomock fixtures from conftest, local-profile mode so no auth
headers are needed (mirrors test_canon_router.py).
"""

import pytest

from app.core.config import settings
from app.models.canon import SourceKind
from app.routers.canon import _source_kind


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


class _SubmitSpy:
    """A submit_job double: records the submission and returns a fixed id WITHOUT
    running the real target (no thread, no provider, no billed call)."""

    def __init__(self, job_id="job-extract-1"):
        self.job_id = job_id
        self.calls = []

    def __call__(self, job_type, target, project_id=None, params=None,
                 exclusive=False):
        self.calls.append({
            "job_type": job_type, "project_id": project_id,
            "params": params or {}, "exclusive": exclusive,
        })
        return self.job_id


# ---------------------------------------------------------------------------
# Pure mapper: source string -> SourceKind
# ---------------------------------------------------------------------------


def test_source_kind_concept_maps_to_concept():
    assert _source_kind("concept") is SourceKind.CONCEPT


def test_source_kind_manuscript_maps_to_draft():
    assert _source_kind("manuscript") is SourceKind.DRAFT


# ---------------------------------------------------------------------------
# Endpoint: queues the dedicated canon.extract job
# ---------------------------------------------------------------------------


def test_extract_queues_canon_extract_job(test_client, local_mode, mock_db,
                                          monkeypatch):
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr("app.routers.canon.submit_job", spy)

    resp = test_client.post(
        f"/projects/{pid}/canon/extract",
        json={"text": "A city that forgets its dead.", "source": "concept",
              "source_ref": "c1"},
    )

    assert resp.status_code == 200
    assert resp.json()["job_id"] == "job-extract-1"
    # exactly one job submitted, of the DEDICATED canon.extract type, scoped to
    # the project, with the table-source cost-meter tag.
    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call["job_type"] == "canon.extract"
    assert call["project_id"] == pid
    assert call["params"]["source"] == "table"


def test_extract_blank_text_422_and_no_job_submitted(test_client, local_mode,
                                                     mock_db, monkeypatch):
    """A blank/whitespace text 422s BEFORE any job is queued — never bill an
    empty extraction."""
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr("app.routers.canon.submit_job", spy)

    resp = test_client.post(
        f"/projects/{pid}/canon/extract",
        json={"text": "   ", "source": "manuscript", "source_ref": "m1"},
    )

    assert resp.status_code == 422
    assert spy.calls == []   # a blank extraction must never queue a job


# ---------------------------------------------------------------------------
# No project-wide exclusive lock: concurrent extracts of DISTINCT sections must
# run in parallel. Double-bill of the SAME text is prevented deeper, by the atomic
# (source_ref, content_hash) claim in _step_canon_extraction (see test_table_service
# / test_table_pipeline). The endpoint just queues the job.
# ---------------------------------------------------------------------------


def test_extract_does_not_serialize_distinct_extracts(test_client, local_mode,
                                                       mock_db, monkeypatch):
    """The endpoint submits WITHOUT exclusive=True, so a second commit/pull for a
    different section while one extraction runs is never rejected — it queues its
    own job (the same-text dedupe lives in the claim, not a project-wide lock)."""
    pid = _make_project(test_client, mock_db)
    spy = _SubmitSpy()
    monkeypatch.setattr("app.routers.canon.submit_job", spy)

    for ref in ("c1", "c2"):
        resp = test_client.post(
            f"/projects/{pid}/canon/extract",
            json={"text": f"section {ref}", "source": "concept", "source_ref": ref},
        )
        assert resp.status_code == 200

    assert len(spy.calls) == 2                       # both queued, neither rejected
    assert all(c["exclusive"] is False for c in spy.calls)  # no project-wide lock
