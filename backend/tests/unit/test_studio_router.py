"""Tests for the Studio router (Phase 5, Task V5 — voice-studio plan §5).

Global surface under ``/studio``: the Models panel (per-action routing, DM3),
the Ledger UI (filtered metadata list + full-text detail + bounded jsonl export,
DM4), and the Rules counters (lifetime fired/dismissed + retire hint, DM2).

TestClient + mongomock from conftest. No project auth is needed — Studio is
global data (routes/ledger/counters). The provider factory is monkeypatched
wherever a route change is observed through a real dispatch (the DM3 review-pass
and the discuss endpoint) — no unit test bills.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.core.database import db
from app.models.review import ReviewIssue
from app.services import (
    document_service,
    model_routing_service as mrs,
    review_pipeline,
    review_service,
)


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
    test_client.get("/projects/")
    user = mock_db.users.find_one({"username": "local"})
    result = mock_db.projects.insert_one({
        "title": "T", "owner_id": str(user["_id"]),
        "genre": ["Science Fiction"], "target_audience": "General Audience",
        "description": "d", "deleted_at": None,
    })
    return str(result.inserted_id)


# ===========================================================================
# Models panel (DM3)
# ===========================================================================


def test_get_models_merges_defaults_and_overrides(test_client, mock_db):
    # haiku carries NO effort (Binding 7) — the 2-arg override stores effort=None.
    mrs.set_route("review.comments", "haiku")
    resp = test_client.get("/studio/models")
    assert resp.status_code == 200
    routes = resp.json()["routes"]

    def _route_fields(row):
        # display meta (GW3.2 b) rides alongside — compare the route fields only.
        return {k: v for k, v in row.items() if k != "meta"}

    # default, untouched
    assert _route_fields(routes["review.letter"]) == {"model": "opus", "effort": "high",
                                                       "is_override": False}
    # override merged + flagged (nullable effort surfaces as null)
    assert _route_fields(routes["review.comments"]) == {"model": "haiku", "effort": None,
                                                         "is_override": True}


def test_get_models_lists_managed_read_only_rows(test_client, mock_db):
    resp = test_client.get("/studio/models")
    managed = {m["workflow"] for m in resp.json()["managed"]}
    assert "continuity.verify" in managed
    assert "canon.extraction" in managed
    # managed rows are NOT in the editable routes table
    routes = resp.json()["routes"]
    assert "continuity.verify" not in routes


def test_models_payload_attaches_meta_to_routable_and_managed_rows(test_client, mock_db):
    # GW3.2 (b): every routable + managed row carries display meta (role +
    # description). ADVISORY ONLY — the recommendation never changes routing.
    payload = test_client.get("/studio/models").json()
    assert all(row.get("meta", {}).get("role") for row in payload["routes"].values())
    assert all(row.get("meta", {}).get("description") for row in payload["managed"])


def test_put_override_valid(test_client, mock_db):
    # a haiku route carries no effort — omit it (effort-on-haiku would 422).
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"review.comments": {"model": "haiku"}}},
    )
    assert resp.status_code == 200
    assert resp.json()["routes"]["review.comments"]["model"] == "haiku"
    assert mrs.get_route("review.comments") == ("haiku", None)


def test_put_unknown_workflow_422(test_client, mock_db):
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"bogus.flow": {"model": "haiku", "effort": "high"}}},
    )
    assert resp.status_code == 422


def test_put_managed_workflow_422(test_client, mock_db):
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"continuity.verify": {"model": "haiku", "effort": "high"}}},
    )
    assert resp.status_code == 422


def test_put_bad_model_alias_422(test_client, mock_db):
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"review.comments": {"model": "gpt-4", "effort": "high"}}},
    )
    assert resp.status_code == 422


def test_put_bad_effort_422(test_client, mock_db):
    # effort is a low|medium|high enum — a bad value is a 422 at request parse.
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"review.comments": {"model": "haiku", "effort": "turbo"}}},
    )
    assert resp.status_code == 422


def test_put_partial_invalid_persists_nothing(test_client, mock_db):
    """N2: a body mixing a VALID override with an invalid one must 422 and
    persist NOTHING. set_route persists eagerly per entry, so the old loop
    landed the valid override before it reached the invalid one (half-applied) —
    validate-all-then-persist-all closes that. The valid entry comes FIRST in
    the body so the eager-persist bug would leave it landed."""
    resp = test_client.put(
        "/studio/models",
        json={
            "overrides": {
                "review.comments": {"model": "opus", "effort": "high"},  # valid, first
                "bogus.flow": {"model": "opus", "effort": "high"},        # unknown -> invalid
            }
        },
    )
    assert resp.status_code == 422
    # the valid override must NOT have landed — the whole body was rejected
    assert mrs.get_route("review.comments") == ("sonnet", "high")  # still the code default
    routes = test_client.get("/studio/models").json()["routes"]
    assert routes["review.comments"]["is_override"] is False


def test_put_partial_bad_alias_persists_nothing(test_client, mock_db):
    """N2 (alias variant): a valid entry followed by a bad-alias entry also 422s
    with nothing written."""
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {
            "review.comments": {"model": "opus", "effort": "high"},   # valid, first
            "review.fix": {"model": "gpt-4", "effort": "high"},        # bad alias
        }},
    )
    assert resp.status_code == 422
    assert mrs.get_route("review.comments") == ("sonnet", "high")
    assert mrs.get_route("review.fix") == ("sonnet", "high")


def test_reset_route(test_client, mock_db):
    mrs.set_route("review.comments", "haiku")
    resp = test_client.post("/studio/models/reset/review.comments")
    assert resp.status_code == 200
    assert resp.json()["is_override"] is False
    assert mrs.get_route("review.comments") == ("sonnet", "high")


def test_reset_without_override_is_idempotent_200(test_client, mock_db):
    # a valid workflow that never had an override -> 200, never 422 (§5.2)
    resp = test_client.post("/studio/models/reset/review.comments")
    assert resp.status_code == 200
    assert resp.json()["model"] == "sonnet"


def test_reset_unknown_workflow_422(test_client, mock_db):
    resp = test_client.post("/studio/models/reset/bogus.flow")
    assert resp.status_code == 422


# --- DM4: fable alias + xhigh effort + effort-on-haiku gate ------------------


def test_put_fable_xhigh_200(test_client, mock_db):
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"table.editor": {"model": "fable", "effort": "xhigh"}}},
    )
    assert resp.status_code == 200
    row = resp.json()["routes"]["table.editor"]
    # display meta (GW3.2 b) rides alongside — compare the route fields only.
    assert {k: v for k, v in row.items() if k != "meta"} == {
        "model": "fable", "effort": "xhigh", "is_override": True}
    assert mrs.get_route("table.editor") == ("fable", "xhigh")


def test_put_effort_on_haiku_422_with_clear_message(test_client, mock_db):
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"table.editor": {"model": "haiku", "effort": "high"}}},
    )
    assert resp.status_code == 422
    assert "effort" in str(resp.json()["detail"]).lower()
    assert mrs.get_route("table.editor") == ("opus", "high")   # nothing persisted


def test_put_haiku_without_effort_200_persists_null(test_client, mock_db):
    resp = test_client.put(
        "/studio/models",
        json={"overrides": {"table.editor": {"model": "haiku"}}},
    )
    assert resp.status_code == 200
    assert resp.json()["routes"]["table.editor"]["effort"] is None
    assert mrs.get_route("table.editor") == ("haiku", None)


# --- DM3: override reaches the NEXT review's comments pass only --------------


class _RecResp:
    def __init__(self, content):
        self.content = content
        self.is_error = False
        self.ledger_entry_id = None
        self.deltas = []


class _RecProvider:
    def __init__(self, model, effort, sink):
        self.model, self.effort, self.sink = model, effort, sink

    def chat(self, prompt, system_prompt=None, on_delta=None, workflow=None,
             project_id=None, job_id=None, allowed_tools=None, max_turns=None,
             cache_prefix=None):
        self.sink.append({"model": self.model, "workflow": workflow})
        if workflow == "review.letter":
            return _RecResp(json.dumps({"letter_md": "Dear writer.", "scorecard": []}))
        if workflow == "review.comments":
            return _RecResp(json.dumps({"issues": []}))
        return _RecResp("{}")


class _Ctx:
    def __init__(self, job_id="job-1"):
        self.job_id = job_id

    def emit(self, kind, data=None):
        pass


def test_route_override_changes_next_comments_model_not_letter(
    test_client, local_mode, mock_db, monkeypatch
):
    pid = _make_project(test_client, mock_db)
    document_service.save_blocks(pid, [{"id": "b1", "type": "paragraph",
                                        "text": "She walked slowly across the room."}])
    document_service.snapshot(pid, "v1")

    sink = []
    monkeypatch.setattr(
        review_pipeline, "get_provider",
        lambda model="opus", effort="high", timeout=600: _RecProvider(model, effort, sink),
    )

    # Change the comments route through the Studio endpoint (haiku → no effort).
    assert test_client.put(
        "/studio/models",
        json={"overrides": {"review.comments": {"model": "haiku"}}},
    ).status_code == 200

    review = review_service.create_review(pid, version_number=0,
                                          depth="letter+comments", job_id="job-1")
    review_pipeline.run_review(_Ctx(), pid, review["_id"], "letter+comments")

    by_wf = {c["workflow"]: c["model"] for c in sink}
    assert by_wf["review.comments"] == "haiku"   # the new route, this pass only
    assert by_wf["review.letter"] == "opus"      # letter route untouched


# NOTE: test_discuss_reads_route_at_dispatch was removed in GW3 Phase 2 — the
# per-issue reviews `discuss` endpoint is retired (spec §2 retirement schedule).
# Route-at-dispatch behavior remains covered for surviving workflows above.


# ===========================================================================
# Ledger (DM4)
# ===========================================================================


def _seed_ledger(entry_id=None, ts=None, workflow="review.comments", model="claude-sonnet-5",
                 project_id="proj-1", outcome=None, cost_usd=0.01, prompt="P", output="O",
                 outcome_events=None, input_tokens=100, output_tokens=50):
    # input_tokens/output_tokens/cost_usd are parameterized (F14) so the sort
    # test can seed varied numeric rows through this ONE canonical fixture
    # instead of hand-rolling insert_one docs that can drift. Defaults preserve
    # every existing caller.
    entry_id = entry_id or uuid.uuid4().hex
    db.db.ledger_entries.insert_one({
        "_id": entry_id,
        "ts": ts or datetime.now(timezone.utc),
        "workflow": workflow, "provider": "sdk", "model": model,
        "prompt": prompt, "system_prompt": "SYS", "output": output,
        "is_error": False, "input_tokens": input_tokens, "output_tokens": output_tokens,
        "cost_usd": cost_usd, "duration_ms": 1200, "session_id": None,
        "project_id": project_id, "job_id": None,
        "outcome_events": outcome_events or [], "outcome": outcome,
    })
    return entry_id


def test_ledger_list_filters_by_workflow_model_outcome_date(test_client, mock_db):
    now = datetime.now(timezone.utc)
    _seed_ledger(workflow="review.letter", model="claude-opus-4-8", ts=now,
                outcome="accepted")
    _seed_ledger(workflow="review.comments", model="claude-sonnet-5", ts=now,
                outcome="dismissed")
    _seed_ledger(workflow="jazz.pitches", model="claude-opus-4-8", ts=now)

    resp = test_client.get("/studio/ledger", params={"workflow": "review.comments"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["entries"][0]["workflow"] == "review.comments"

    resp = test_client.get("/studio/ledger", params={"model": "claude-opus-4-8"})
    assert resp.json()["total"] == 2

    resp = test_client.get("/studio/ledger", params={"outcome": "dismissed"})
    assert resp.json()["total"] == 1
    assert resp.json()["entries"][0]["workflow"] == "review.comments"

    # date-range: ts_from/ts_to actually bound the list (this is where the
    # export's tighten-only bug lived — the list test never exercised it).
    older = now - timedelta(days=10)
    newer = now + timedelta(days=10)
    _seed_ledger(workflow="review.fix", ts=older, prompt="OLDER-ROW")
    _seed_ledger(workflow="review.fix", ts=newer, prompt="NEWER-ROW")

    cutoff = now - timedelta(days=1)
    resp = test_client.get("/studio/ledger", params={"ts_to": cutoff.isoformat()})
    body = resp.json()
    assert body["total"] == 1
    assert body["entries"][0]["workflow"] == "review.fix"

    resp = test_client.get("/studio/ledger", params={"ts_from": (now + timedelta(days=1)).isoformat()})
    body = resp.json()
    assert body["total"] == 1
    assert body["entries"][0]["workflow"] == "review.fix"


def test_ledger_unlabeled_outcome_filter(test_client, mock_db):
    """DM2: outcome=unlabeled = {outcome:null, is_error != true} — pre-3.0 rows
    plus not-yet-decided rows, NEVER error rows (they display as `error`)."""
    _seed_ledger(outcome=None)                       # unlabeled (null, non-error)
    _seed_ledger(outcome="accepted")                 # resolved — excluded
    # an error row: null outcome BUT is_error True — excluded from unlabeled
    err_id = uuid.uuid4().hex
    db.db.ledger_entries.insert_one({
        "_id": err_id, "ts": datetime.now(timezone.utc), "workflow": "table.editor",
        "provider": "sdk", "model": "m", "prompt": "p", "system_prompt": "s",
        "output": "o", "is_error": True, "outcome": None, "outcome_events": [],
        "project_id": "proj-1"})

    resp = test_client.get("/studio/ledger", params={"outcome": "unlabeled"})
    assert resp.json()["total"] == 1                 # only the null non-error row
    # the real outcome filter still excludes unlabeled rows
    assert test_client.get("/studio/ledger",
                           params={"outcome": "accepted"}).json()["total"] == 1


# --- DM3: output/prompt search + snippet + effort in the list ----------------


def test_ledger_output_search_returns_matches_with_snippet(test_client, mock_db):
    _seed_ledger(output="The quick brown fox jumps over the lazy dog.", prompt="P1")
    _seed_ledger(output="Nothing relevant here.", prompt="P2")
    body = test_client.get("/studio/ledger", params={"output_q": "brown fox"}).json()
    assert body["total"] == 1
    row = body["entries"][0]
    assert "brown fox" in row["match_snippet"]
    # still metadata-only — the full blob is never returned in the list
    assert "output" not in row and "prompt" not in row


def test_ledger_output_search_is_case_insensitive(test_client, mock_db):
    _seed_ledger(output="MixedCase Sentence Here.")
    body = test_client.get("/studio/ledger", params={"output_q": "mixedcase"}).json()
    assert body["total"] == 1


def test_ledger_output_search_escapes_regex_specials(test_client, mock_db):
    # a writer pasting manuscript prose with () . [] matches LITERALLY, not as a
    # regex pattern.
    _seed_ledger(output="a line (with parens) and a dot.")
    body = test_client.get("/studio/ledger",
                           params={"output_q": "(with parens)"}).json()
    assert body["total"] == 1


def test_ledger_prompt_search_with_snippet(test_client, mock_db):
    _seed_ledger(prompt="please find THIS token inside the prompt", output="O")
    _seed_ledger(prompt="unrelated", output="O")
    body = test_client.get("/studio/ledger", params={"prompt_q": "THIS token"}).json()
    assert body["total"] == 1
    assert "THIS token" in body["entries"][0]["match_snippet"]


def test_ledger_no_search_has_no_snippet(test_client, mock_db):
    _seed_ledger(output="hello")
    row = test_client.get("/studio/ledger").json()["entries"][0]
    assert "match_snippet" not in row


def test_ledger_list_row_carries_effort(test_client, mock_db):
    eid = uuid.uuid4().hex
    db.db.ledger_entries.insert_one({
        "_id": eid, "ts": datetime.now(timezone.utc), "workflow": "table.editor",
        "provider": "sdk", "model": "claude-fable-5", "prompt": "p",
        "system_prompt": "s", "output": "o", "is_error": False, "outcome": None,
        "outcome_events": [], "project_id": "proj-1", "effort": "xhigh"})
    row = test_client.get("/studio/ledger").json()["entries"][0]
    assert row["effort"] == "xhigh"


def test_ledger_list_row_carries_project_title(test_client, mock_db):
    """UAT #4: each row resolves its project_id -> the current story title."""
    result = mock_db.projects.insert_one({"title": "The Fall", "deleted_at": None})
    _seed_ledger(project_id=str(result.inserted_id))
    row = test_client.get("/studio/ledger").json()["entries"][0]
    assert row["project_title"] == "The Fall"


def test_ledger_list_title_none_for_unresolvable_project(test_client, mock_db):
    """A legacy/non-ObjectId (or deleted) project_id resolves to null, not a 500."""
    _seed_ledger(project_id="proj-legacy-not-an-objectid")
    resp = test_client.get("/studio/ledger")
    assert resp.status_code == 200
    assert resp.json()["entries"][0]["project_title"] is None


def test_ledger_pagination(test_client, mock_db):
    for i in range(5):
        _seed_ledger(ts=datetime.now(timezone.utc) + timedelta(seconds=i))
    resp = test_client.get("/studio/ledger", params={"page": 1, "limit": 2})
    body = resp.json()
    assert body["total"] == 5
    assert len(body["entries"]) == 2
    resp2 = test_client.get("/studio/ledger", params={"page": 3, "limit": 2})
    assert len(resp2.json()["entries"]) == 1


def test_ledger_list_metadata_only_no_prompt_text(test_client, mock_db):
    _seed_ledger(prompt="SECRET PROMPT", output="SECRET OUTPUT")
    resp = test_client.get("/studio/ledger")
    row = resp.json()["entries"][0]
    assert "prompt" not in row
    assert "output" not in row
    assert "system_prompt" not in row
    # metadata is present
    assert row["model"] and row["cost_usd"] is not None


def test_ledger_detail_returns_full_prompt_output(test_client, mock_db):
    eid = _seed_ledger(prompt="FULL PROMPT", output="FULL OUTPUT")
    resp = test_client.get(f"/studio/ledger/{eid}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["prompt"] == "FULL PROMPT"
    assert body["output"] == "FULL OUTPUT"
    assert body["system_prompt"] == "SYS"
    assert "_id" not in body and body["id"] == eid


def test_ledger_detail_unknown_404(test_client, mock_db):
    resp = test_client.get("/studio/ledger/nope")
    assert resp.status_code == 404


# --- server-side sort (a page-local client sort would only reorder the
# current 50-row page — "highest cost" must reflect the OVERALL filtered set,
# not just page 1's rows sorted by the old ts-desc order) -------------------


def test_ledger_sorts_full_filtered_set_server_side(test_client, mock_db):
    now = datetime.now(timezone.utc)
    # ts is INVERSELY correlated with cost (highest cost = OLDEST ts) so that the
    # default ts-desc order would put page 1 (the newest 50 rows) at LOW cost
    # values — a page-local "sort" would report a wrong max, catching the bug.
    # Seed through the canonical _seed_ledger fixture (F14) so this test's row
    # shape can't drift from every other ledger test.
    for i in range(60):  # > one page (limit=50), so a page-local sort would be caught
        _seed_ledger(entry_id=f"e{i}", ts=now - timedelta(seconds=i),
                     workflow="table.editor", model="opus", outcome="ok",
                     cost_usd=float(i), input_tokens=1000 - i, output_tokens=i * 2)

    r = test_client.get(
        "/studio/ledger", params={"sort_by": "cost", "sort_dir": "desc", "limit": 50}
    ).json()
    costs = [e["cost_usd"] for e in r["entries"]]
    assert costs[0] == 59.0  # overall max, not "top of page 1 by ts"
    assert costs == sorted(costs, reverse=True)

    r2 = test_client.get(
        "/studio/ledger", params={"sort_by": "input", "sort_dir": "asc", "limit": 50}
    ).json()
    ins = [e["input_tokens"] for e in r2["entries"]]
    assert ins == sorted(ins)


def test_ledger_default_sort_unchanged_and_bad_field_422(test_client, mock_db):
    assert test_client.get("/studio/ledger").status_code == 200  # ts desc, as today
    assert test_client.get("/studio/ledger", params={"sort_by": "prompt"}).status_code == 422
    assert test_client.get("/studio/ledger", params={"sort_dir": "sideways"}).status_code == 422


# --- DM1: ledger annotations (label / category / feedback) -------------------


def test_patch_ledger_label_sets_fields_and_returns_row(test_client, mock_db):
    # seed the category set so "voice" validates
    test_client.get("/studio/ledger/categories")
    eid = _seed_ledger(prompt="P", output="O")
    resp = test_client.patch(f"/studio/ledger/{eid}/label", json={
        "label": "bad", "category": "voice", "output_feedback": "too purple"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["label"] == "bad"
    assert body["category"] == "voice"
    assert body["output_feedback"] == "too purple"
    assert body["id"] == eid


def test_patch_ledger_label_partial_leaves_others(test_client, mock_db):
    eid = _seed_ledger()
    test_client.patch(f"/studio/ledger/{eid}/label", json={"label": "good"})
    test_client.patch(f"/studio/ledger/{eid}/label", json={"output_feedback": "ok"})
    row = db.db.ledger_entries.find_one({"_id": eid})
    assert row["label"] == "good" and row["output_feedback"] == "ok"


def test_patch_ledger_label_unknown_id_404(test_client, mock_db):
    resp = test_client.patch("/studio/ledger/nope/label", json={"label": "good"})
    assert resp.status_code == 404


def test_patch_ledger_label_bad_label_422(test_client, mock_db):
    eid = _seed_ledger()
    resp = test_client.patch(f"/studio/ledger/{eid}/label", json={"label": "maybe"})
    assert resp.status_code == 422


def test_patch_ledger_label_unknown_category_422(test_client, mock_db):
    test_client.get("/studio/ledger/categories")
    eid = _seed_ledger()
    resp = test_client.patch(f"/studio/ledger/{eid}/label",
                             json={"category": "not_real"})
    assert resp.status_code == 422


def test_patch_ledger_label_oversize_feedback_422(test_client, mock_db):
    eid = _seed_ledger()
    resp = test_client.patch(f"/studio/ledger/{eid}/label",
                             json={"output_feedback": "x" * 501})
    assert resp.status_code == 422


def test_patch_ledger_label_row_vanishes_after_write_is_404_not_500(
    test_client, mock_db, monkeypatch
):
    """Fix E(a): the existence check at the top passes, but the row is gone by
    the time the handler re-fetches it after set_annotation (e.g. deleted
    concurrently, or set_annotation itself swallowed a DB exception and
    returned None). The handler must honor set_annotation's return rather than
    blindly re-fetching+dict()-ing a possibly-missing row — a vanished row is a
    404, never an unguarded `dict(None)` 500."""
    eid = _seed_ledger(prompt="P", output="O")

    from app.services import ledger_annotations_service

    def _stub_set_annotation(entry_id, **kwargs):
        # Simulate the write not landing (swallowed failure) AND the row being
        # gone by the time the handler would re-fetch it.
        db.db.ledger_entries.delete_one({"_id": entry_id})
        return None

    monkeypatch.setattr(ledger_annotations_service, "set_annotation",
                        _stub_set_annotation)

    resp = test_client.patch(f"/studio/ledger/{eid}/label", json={"label": "good"})
    assert resp.status_code == 404


def test_patch_ledger_label_write_failure_is_500_not_stale_200(
    test_client, mock_db, monkeypatch
):
    """Fix E(b): set_annotation returns None (a swallowed write failure) but the
    row is still present (unchanged/stale). The handler must not silently
    return the stale row with a 200 — the edit was lost, so this is a 500, not
    a false success."""
    eid = _seed_ledger(prompt="P", output="O")

    from app.services import ledger_annotations_service
    monkeypatch.setattr(ledger_annotations_service, "set_annotation",
                        lambda entry_id, **kwargs: None)

    resp = test_client.patch(f"/studio/ledger/{eid}/label", json={"label": "good"})
    assert resp.status_code == 500


def test_ledger_categories_get_seeds_five(test_client, mock_db):
    resp = test_client.get("/studio/ledger/categories")
    assert resp.status_code == 200
    cats = resp.json()["categories"]
    assert cats == ["voice", "structure_tension", "character",
                    "continuity_canon", "instruction_following"]


def test_ledger_categories_post_adds_one(test_client, mock_db):
    test_client.get("/studio/ledger/categories")
    resp = test_client.post("/studio/ledger/categories", json={"name": "Pacing"})
    assert resp.status_code == 200
    cats = resp.json()["categories"]
    assert "pacing" in cats
    # visible on the next GET
    assert "pacing" in test_client.get("/studio/ledger/categories").json()["categories"]


def test_ledger_list_row_carries_label_and_category(test_client, mock_db):
    test_client.get("/studio/ledger/categories")
    eid = _seed_ledger()
    test_client.patch(f"/studio/ledger/{eid}/label",
                      json={"label": "good", "category": "voice"})
    row = test_client.get("/studio/ledger").json()["entries"][0]
    assert row["label"] == "good" and row["category"] == "voice"
    # still metadata-only
    assert "prompt" not in row and "output" not in row


def test_ledger_export_jsonl(test_client, mock_db):
    _seed_ledger(prompt="A")
    _seed_ledger(prompt="B")
    resp = test_client.get("/studio/ledger/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/x-ndjson")
    assert "attachment" in resp.headers["content-disposition"]
    lines = [ln for ln in resp.text.strip().split("\n") if ln]
    assert len(lines) == 2
    # each line is a full row (prompt present)
    for ln in lines:
        assert "prompt" in json.loads(ln)


def test_export_line_count_matches_filtered_db_count(test_client, mock_db):
    now = datetime.now(timezone.utc)
    for i in range(4):
        _seed_ledger(workflow="review.comments", ts=now - timedelta(minutes=i))
    _seed_ledger(workflow="jazz.pitches", ts=now)

    resp = test_client.get("/studio/ledger/export", params={"workflow": "review.comments"})
    lines = [ln for ln in resp.text.strip().split("\n") if ln]
    total = int(resp.headers["X-Total-Count"])
    assert len(lines) == total == 4


def test_export_respects_caller_ts_to_earlier_than_t0(test_client, mock_db):
    """The t0 bound is tighten-only: a caller-supplied ts_to EARLIER than t0
    must survive (min-bound, never replace). Regression: the export used to
    overwrite ts_to with t0 unconditionally, so a writer filtering to a past
    ts_to got every row up to the present — and X-Total-Count agreed with the
    broken filter, masking it (DM4's invariant is only as good as the filter
    it counts)."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    _seed_ledger(ts=cutoff - timedelta(days=1), prompt="OLD")     # before ts_to
    _seed_ledger(ts=cutoff + timedelta(days=1), prompt="NEWER")   # after ts_to, before t0

    resp = test_client.get("/studio/ledger/export",
                           params={"ts_to": cutoff.isoformat()})
    lines = [ln for ln in resp.text.strip().split("\n") if ln]
    assert "NEWER" not in resp.text                  # the caller's ts_to held
    assert len(lines) == 1
    assert int(resp.headers["X-Total-Count"]) == 1    # count matches the SAME filter


def test_export_bounded_at_t0_excludes_later_rows(test_client, mock_db):
    now = datetime.now(timezone.utc)
    _seed_ledger(ts=now - timedelta(minutes=1))
    _seed_ledger(ts=now - timedelta(minutes=2))
    # A row stamped in the FUTURE stands in for one inserted after t0 — the
    # export's ts<=t0 bound must exclude it from both the stream and the count.
    _seed_ledger(ts=now + timedelta(days=1), prompt="FUTURE")

    resp = test_client.get("/studio/ledger/export")
    lines = [ln for ln in resp.text.strip().split("\n") if ln]
    assert len(lines) == 2
    assert int(resp.headers["X-Total-Count"]) == 2
    assert "FUTURE" not in resp.text


def test_export_naive_ts_to_does_not_500(test_client, mock_db):
    """The Ledger panel's <input type="datetime-local"> emits tz-NAIVE strings
    ('2026-07-05T14:30'). `_parse_ts` must normalize them to UTC — otherwise the
    export handler's ``min(naive_ts_to, aware_t0)`` raises TypeError → HTTP 500
    on the DM4 export control, while the /ledger list endpoint (which passes the
    naive value straight to Mongo) does not crash — a confusing export-only
    failure. Regression for the final-review B1 defect."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    _seed_ledger(ts=cutoff - timedelta(days=1), prompt="OLD")     # before ts_to
    _seed_ledger(ts=cutoff + timedelta(days=1), prompt="NEWER")   # after ts_to

    # Exactly what a datetime-local input posts: no timezone offset.
    naive_ts_to = cutoff.replace(tzinfo=None).isoformat()
    resp = test_client.get("/studio/ledger/export", params={"ts_to": naive_ts_to})

    assert resp.status_code == 200                      # no 500 from the tz mismatch
    lines = [ln for ln in resp.text.strip().split("\n") if ln]
    assert "NEWER" not in resp.text                     # naive ts_to read as UTC; bound holds
    assert len(lines) == 1
    assert int(resp.headers["X-Total-Count"]) == 1


def test_ledger_list_applies_tz_offset_to_naive_bound(test_client, mock_db):
    """Fix #3: <input type=datetime-local> posts a tz-NAIVE local wall-clock
    time. Interpreting it as UTC skews the window by the user's offset. The
    frontend passes new Date().getTimezoneOffset() as tz_offset_minutes; the
    server converts the naive local time to the correct UTC instant
    (utc = local + offset).

    User in UTC-5 (getTimezoneOffset() == +300). A row sits at 04:00Z. The user
    filters ts_to = '2026-07-05T00:00' LOCAL (== 05:00Z). With the offset the
    bound is 05:00Z so the 04:00Z row is included; treated as naive-UTC the bound
    would be 00:00Z and the row would wrongly drop out."""
    row_ts = datetime(2026, 7, 5, 4, 0, tzinfo=timezone.utc)
    _seed_ledger(ts=row_ts, workflow="review.fix", prompt="OFFSET-ROW")

    naive_local_to = "2026-07-05T00:00"   # local wall clock in UTC-5

    # Without the offset the naive value is read as 00:00Z and excludes the row.
    resp = test_client.get("/studio/ledger", params={"ts_to": naive_local_to})
    assert resp.json()["total"] == 0

    # With getTimezoneOffset()==+300 the bound becomes 05:00Z and includes it.
    resp = test_client.get("/studio/ledger",
                           params={"ts_to": naive_local_to, "tz_offset_minutes": 300})
    body = resp.json()
    assert body["total"] == 1
    assert body["entries"][0]["workflow"] == "review.fix"


def test_ledger_export_applies_tz_offset_to_naive_bound(test_client, mock_db):
    """Fix #3 on the export path: the same naive-local bound + tz_offset_minutes
    correctly widens the window, and X-Total-Count agrees with the stream."""
    row_ts = datetime(2026, 7, 5, 4, 0, tzinfo=timezone.utc)
    _seed_ledger(ts=row_ts, prompt="OFFSET-EXPORT")
    naive_local_to = "2026-07-05T00:00"

    resp = test_client.get("/studio/ledger/export",
                           params={"ts_to": naive_local_to, "tz_offset_minutes": 300})
    lines = [ln for ln in resp.text.strip().split("\n") if ln]
    assert len(lines) == 1
    assert int(resp.headers["X-Total-Count"]) == 1
    assert "OFFSET-EXPORT" in resp.text


def test_ledger_list_projects_out_blob_fields(test_client, monkeypatch, mock_db):
    """Fix #6: the metadata list must read the collection with a projection so
    the multi-KB prompt/output blobs are never fetched (the docstring promises
    METADATA-ONLY). Spy on find() and assert a projection is passed that
    excludes prompt/output/system_prompt."""
    _seed_ledger(prompt="BIG PROMPT", output="BIG OUTPUT")
    captured = {}
    ledger_name = "ledger_entries"
    real_coll = db.db[ledger_name]

    class _SpyColl:
        def count_documents(self, flt):
            return real_coll.count_documents(flt)

        def find(self, flt, projection=None, *a, **k):
            captured["projection"] = projection
            return real_coll.find(flt, projection, *a, **k)

    from app.routers import studio as studio_mod
    monkeypatch.setattr(studio_mod.db, "db", {ledger_name: _SpyColl()})

    resp = test_client.get("/studio/ledger")
    assert resp.status_code == 200
    proj = captured["projection"]
    assert proj is not None, "list_ledger must pass a projection (metadata-only)"
    # Inclusion projection: metadata fields present, blob fields absent.
    assert proj.get("workflow") == 1 and proj.get("cost_usd") == 1 and proj.get("ts") == 1
    assert "prompt" not in proj and "output" not in proj and "system_prompt" not in proj


# ===========================================================================
# Rules counters (DM2)
# ===========================================================================


def _seed_issue(rule_ids, project_id="proj-1"):
    issue = ReviewIssue(review_id="r1", project_id=project_id, severity="must",
                        dimension="pacing", summary="s", quote="q", rule_ids=rule_ids)
    db.db.review_issues.insert_one(issue.model_dump(by_alias=True))


def _seed_dismissal(rule_ids, at=None):
    _seed_ledger(outcome_events=[{
        "issue_id": uuid.uuid4().hex, "action": "dismissed", "reason": None,
        "rule_ids": rule_ids, "at": at or datetime.now(timezone.utc),
    }])


def test_fired_counter_from_review_issues(test_client, mock_db):
    _seed_issue(["ruleA"])
    _seed_issue(["ruleA", "ruleB"])
    _seed_issue(["ruleB"])
    from app.services import rule_stats_service
    assert rule_stats_service.rule_counters("ruleA")["fired"] == 2
    assert rule_stats_service.rule_counters("ruleB")["fired"] == 2


def test_dismissed_counter_from_ledger_outcome_events(test_client, mock_db):
    _seed_dismissal(["ruleA"])
    _seed_dismissal(["ruleA", "ruleB"])
    # a non-dismissal event must not count
    _seed_ledger(outcome_events=[{"issue_id": "x", "action": "accepted",
                                  "rule_ids": ["ruleA"], "at": datetime.now(timezone.utc)}])
    from app.services import rule_stats_service
    assert rule_stats_service.rule_counters("ruleA")["dismissed"] == 2
    assert rule_stats_service.rule_counters("ruleB")["dismissed"] == 1


def test_dismissal_dedups_duplicate_rule_ids_within_one_event(test_client, mock_db):
    """Fix #5: a single dismissal whose event.rule_ids lists the same rule twice
    is ONE dismissal, not two (a duplicated id must not trip the retire hint
    early)."""
    _seed_dismissal(["ruleA", "ruleA"])          # duplicate within one event
    from app.services import rule_stats_service
    assert rule_stats_service.rule_counters("ruleA")["dismissed"] == 1

    # Three DISTINCT dismissal events (each dup-safe) still reach the hint at 3.
    _seed_dismissal(["ruleA", "ruleA"])
    _seed_dismissal(["ruleA"])
    counters = rule_stats_service.rule_counters("ruleA")
    assert counters["dismissed"] == 3
    assert counters["retire_hint"] is True


def test_counters_are_lifetime_no_window(test_client, mock_db):
    """Old events on old entries count identically to fresh ones — no date
    predicate anywhere (§5.1 user decision)."""
    ancient = datetime(2020, 1, 1, tzinfo=timezone.utc)
    _seed_dismissal(["ruleA"], at=ancient)
    _seed_dismissal(["ruleA"], at=datetime.now(timezone.utc))
    from app.services import rule_stats_service
    assert rule_stats_service.rule_counters("ruleA")["dismissed"] == 2


def test_retire_hint_at_three_lifetime_dismissals(test_client, mock_db):
    from app.services import rule_stats_service
    _seed_dismissal(["ruleA"])
    _seed_dismissal(["ruleA"])
    assert rule_stats_service.rule_counters("ruleA")["retire_hint"] is False
    _seed_dismissal(["ruleA"])
    assert rule_stats_service.rule_counters("ruleA")["retire_hint"] is True


def test_dismissal_event_carries_at_stamp(test_client, mock_db):
    """Audit-trail data check: the dismissal event keeps its ``at`` stamp even
    though no windowing logic reads it."""
    _seed_dismissal(["ruleA"])
    entry = db.db.ledger_entries.find_one({"outcome_events.action": "dismissed"})
    assert entry["outcome_events"][0]["at"] is not None


def test_rule_counters_bulk(test_client, mock_db):
    _seed_issue(["ruleA"])
    _seed_dismissal(["ruleB"])
    resp = test_client.get("/studio/rules/counters",
                           params={"rule_ids": ["ruleA", "ruleB"]})
    assert resp.status_code == 200
    counters = resp.json()["counters"]
    assert counters["ruleA"]["fired"] == 1
    assert counters["ruleA"]["dismissed"] == 0
    assert counters["ruleB"]["dismissed"] == 1


# ===========================================================================
# Ledger search by story title (GW 3.8 PR2)
# ===========================================================================

def _make_titled_project(mock_db, title: str) -> str:
    r = mock_db.projects.insert_one({
        "title": title, "owner_id": "local-oid", "genre": ["Fiction"],
        "target_audience": "adult", "description": "d", "deleted_at": None,
    })
    return str(r.inserted_id)


def _seed_ledger_row(mock_db, project_id: str, when=None) -> None:
    # Production ledger rows carry a STRING _id (see ledger.record_ai_call); mimic
    # that so the response encodes (a bare mongomock ObjectId _id would not).
    mock_db.ledger_entries.insert_one({
        "_id": uuid.uuid4().hex,
        "project_id": project_id,
        "ts": when or datetime(2026, 7, 26, tzinfo=timezone.utc),
        "workflow": "table.editor", "model": "opus", "cost_usd": 0.01,
        "outcome": None, "is_error": False,
    })


def test_ledger_filter_by_partial_title(test_client, mock_db):
    pid_a = _make_titled_project(mock_db, "Alpha in the Deep")
    pid_b = _make_titled_project(mock_db, "Beta Rising")
    _seed_ledger_row(mock_db, pid_a)
    _seed_ledger_row(mock_db, pid_b)

    resp = test_client.get("/studio/ledger", params={"project_title": "alpha"})
    assert resp.status_code == 200
    ids = {row["project_id"] for row in resp.json()["entries"]}
    assert ids == {pid_a}


def test_ledger_title_filter_is_case_insensitive_substring(test_client, mock_db):
    pid = _make_titled_project(mock_db, "The Archive Beneath the Skin")
    _seed_ledger_row(mock_db, pid)
    resp = test_client.get("/studio/ledger", params={"project_title": "ARCHIVE"})
    assert {r["project_id"] for r in resp.json()["entries"]} == {pid}


def test_ledger_title_no_match_returns_empty(test_client, mock_db):
    pid = _make_titled_project(mock_db, "Only Story")
    _seed_ledger_row(mock_db, pid)
    resp = test_client.get("/studio/ledger", params={"project_title": "nonesuch"})
    assert resp.json()["entries"] == []
    assert resp.json()["total"] == 0
