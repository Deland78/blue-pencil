"""Tests for the AI-call ledger (Phase 0).

Every AI call must land in ledger_entries with prompt, output, model, tokens,
dollars, latency, and an outcome placeholder — the value/cost eval substrate
(docs/fdd.md §2.9).
"""

import mongomock
import pytest

from app.core.database import db
from app.services.claude_cli_provider import ClaudeCliResponse


@pytest.fixture()
def ledger_db():
    """Point the global db at a fresh mongomock database."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("ledger_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def _response(**overrides):
    defaults = dict(
        content="Once upon a time...",
        is_error=False,
        session_id="sess-1",
        total_cost_usd=0.0175,
        duration_ms=4200,
        num_turns=1,
        input_tokens=1000,
        output_tokens=500,
    )
    defaults.update(overrides)
    return ClaudeCliResponse(**defaults)


class TestRecordAiCall:
    def test_records_complete_entry(self, ledger_db):
        from app.services.ledger import record_ai_call

        entry_id = record_ai_call(
            workflow="concept.draft",
            provider="sdk",
            model="claude-opus-4-8",
            prompt="Write a story concept about X",
            system_prompt="You are a fiction writer",
            response=_response(),
            project_id="proj-1",
        )

        entry = ledger_db.ledger_entries.find_one({"_id": entry_id})
        assert entry is not None
        assert entry["workflow"] == "concept.draft"
        assert entry["provider"] == "sdk"
        assert entry["model"] == "claude-opus-4-8"
        assert entry["prompt"] == "Write a story concept about X"
        assert entry["system_prompt"] == "You are a fiction writer"
        assert entry["output"] == "Once upon a time..."
        assert entry["input_tokens"] == 1000
        assert entry["output_tokens"] == 500
        assert entry["cost_usd"] == pytest.approx(0.0175)
        assert entry["duration_ms"] == 4200
        assert entry["is_error"] is False
        assert entry["project_id"] == "proj-1"
        assert entry["outcome"] is None  # placeholder until Phase 2 wires outcomes
        assert entry["ts"] is not None

    def test_error_calls_are_recorded(self, ledger_db):
        from app.services.ledger import record_ai_call

        record_ai_call(
            workflow="concept.review",
            provider="sdk",
            model="claude-sonnet-5",
            prompt="p",
            system_prompt=None,
            response=_response(content="Anthropic SDK error: boom", is_error=True),
        )
        entry = ledger_db.ledger_entries.find_one({"workflow": "concept.review"})
        assert entry["is_error"] is True
        assert "boom" in entry["output"]

    def test_records_effort(self, ledger_db):
        from app.services.ledger import record_ai_call

        entry_id = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(), effort="high",
        )
        entry = ledger_db.ledger_entries.find_one({"_id": entry_id})
        assert entry["effort"] == "high"

    def test_effort_defaults_to_none_when_omitted(self, ledger_db):
        from app.services.ledger import record_ai_call

        entry_id = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        entry = ledger_db.ledger_entries.find_one({"_id": entry_id})
        assert entry["effort"] is None

    def test_records_cache_tokens_off_response(self, ledger_db):
        # Component 4: record_ai_call must persist the cache read/write token
        # counts by reading them off the response object (the same way it reads
        # response.input_tokens), so both providers get it for free.
        from app.services.ledger import record_ai_call

        resp = ClaudeCliResponse(
            content="x", cache_read_tokens=1200, cache_write_tokens=800)
        entry_id = record_ai_call(
            workflow="table.editor",
            provider="sdk",
            model="claude-opus-4-8",
            prompt="p",
            system_prompt=None,
            response=resp,
        )
        row = ledger_db.ledger_entries.find_one({"_id": entry_id})
        assert row["cache_read_tokens"] == 1200
        assert row["cache_write_tokens"] == 800

    def test_records_annotation_defaults(self, ledger_db):
        """Phase-5 plan Task 1 Step 4: every inserted row carries the four
        annotation fields (label/category/prompt_feedback/output_feedback) as
        explicit None defaults, not merely absent, so a partial $set later
        (ledger_annotations_service) always has a baseline to update."""
        from app.services.ledger import record_ai_call

        entry_id = record_ai_call(
            workflow="x", provider="p", model="m", prompt="pr",
            system_prompt=None, response=_response(),
        )

        entry = ledger_db.ledger_entries.find_one({"_id": entry_id})
        for key in ("label", "category", "prompt_feedback", "output_feedback"):
            assert key in entry
            assert entry[key] is None

    def test_no_db_is_a_safe_noop(self):
        from app.services.ledger import record_ai_call

        original_client, original_db = db.client, db.db
        db.client, db.db = None, None
        try:
            result = record_ai_call(
                workflow="w", provider="sdk", model="m", prompt="p",
                system_prompt=None, response=_response(),
            )
            assert result is None  # no crash, no id
        finally:
            db.client, db.db = original_client, original_db

    def test_set_outcome_updates_entry(self, ledger_db):
        from app.services.ledger import record_ai_call, set_outcome

        entry_id = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        set_outcome(entry_id, {"issue_id": "i1", "action": "accepted"})
        assert ledger_db.ledger_entries.find_one({"_id": entry_id})["outcome"] == "accepted"

    def test_set_outcome_appends_events_and_aggregates(self, ledger_db):
        from app.services.ledger import record_ai_call, set_outcome

        entry_id = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        set_outcome(entry_id, {"issue_id": "i1", "action": "accepted"})
        set_outcome(entry_id, {"issue_id": "i2", "action": "accepted"})

        entry = ledger_db.ledger_entries.find_one({"_id": entry_id})
        assert len(entry["outcome_events"]) == 2
        assert entry["outcome_events"][0]["issue_id"] == "i1"
        assert entry["outcome_events"][0]["action"] == "accepted"
        assert entry["outcome_events"][0]["at"] is not None  # stamped when absent
        assert entry["outcome"] == "accepted"  # all accepted -> accepted

    def test_outcome_aggregate_mixed_is_partially_applied(self, ledger_db):
        from app.services.ledger import record_ai_call, set_outcome

        mixed = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        set_outcome(mixed, {"issue_id": "i1", "action": "accepted"})
        set_outcome(mixed, {"issue_id": "i2", "action": "dismissed"})
        assert ledger_db.ledger_entries.find_one({"_id": mixed})["outcome"] == "partially_applied"

        # every event dismissed/rejected -> dismissed
        rejected = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        set_outcome(rejected, {"issue_id": "i1", "action": "rejected"})
        set_outcome(rejected, {"issue_id": "i2", "action": "dismissed"})
        assert ledger_db.ledger_entries.find_one({"_id": rejected})["outcome"] == "dismissed"

        # an unknown action is a programmer error
        with pytest.raises(ValueError):
            set_outcome(mixed, {"issue_id": "i3", "action": "bogus"})

    def test_set_outcome_accepts_retired_verb(self, ledger_db):
        """GW 3.4 D3: 'retired' is a valid canon-retire outcome verb (no raise).
        A lone retired event and an accepted+retired mix (used, then withdrawn)
        both roll up to the catch-all 'partially_applied'."""
        from app.services.ledger import record_ai_call, set_outcome

        entry_id = record_ai_call(
            workflow="canon.extraction", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        set_outcome(entry_id, {"fact_id": "f1", "action": "retired"})   # no raise
        row = ledger_db.ledger_entries.find_one({"_id": entry_id})
        assert row["outcome_events"][-1]["action"] == "retired"
        assert row["outcome"] == "partially_applied"

        # accepted then retired (used, then withdrawn) also rolls up to the catch-all
        mixed = record_ai_call(
            workflow="canon.extraction", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        set_outcome(mixed, {"fact_id": "f2", "action": "accepted"})
        set_outcome(mixed, {"fact_id": "f2", "action": "retired"})
        assert ledger_db.ledger_entries.find_one({"_id": mixed})["outcome"] == "partially_applied"

    def test_set_outcome_concurrent_events_both_survive(self, ledger_db):
        """Events are appended with $push, so no event is lost to a
        read-modify-write race. Two events land, both survive, and the
        aggregate reflects both."""
        from app.services.ledger import record_ai_call, set_outcome

        entry_id = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )

        # Interleave two callers hitting the same entry.
        import threading

        barrier = threading.Barrier(2)

        def push(issue_id, action):
            barrier.wait()
            set_outcome(entry_id, {"issue_id": issue_id, "action": action})

        t1 = threading.Thread(target=push, args=("i1", "accepted"))
        t2 = threading.Thread(target=push, args=("i2", "dismissed"))
        t1.start(); t2.start(); t1.join(); t2.join()

        entry = ledger_db.ledger_entries.find_one({"_id": entry_id})
        issue_ids = {e["issue_id"] for e in entry["outcome_events"]}
        assert issue_ids == {"i1", "i2"}          # neither event dropped
        assert len(entry["outcome_events"]) == 2
        assert entry["outcome"] == "partially_applied"  # one accepted, one dismissed


class TestReplaceOutcome:
    """Group D3: a SHARED ledger row (many pitch slips, one billed call) settles
    its outcome by LAST-WRITE-WINS, never append-only — so a transient/racing
    settle can't permanently poison the row."""

    def test_replace_outcome_is_last_write_wins(self, ledger_db):
        from app.services.ledger import record_ai_call, replace_outcome

        entry_id = record_ai_call(
            workflow="table.riff.pitches", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        # A transient settle poisons the row to accepted...
        replace_outcome(entry_id, {"action": "accepted", "reply_to": 1})
        assert ledger_db.ledger_entries.find_one({"_id": entry_id})["outcome"] == "accepted"
        # ...a later authoritative settle recomputes and WINS (not a mix).
        replace_outcome(entry_id, {"action": "dismissed", "reply_to": 1})
        entry = ledger_db.ledger_entries.find_one({"_id": entry_id})
        assert entry["outcome"] == "dismissed"                 # NOT partially_applied
        assert len(entry["outcome_events"]) == 1               # replaced, not appended
        assert entry["outcome_events"][0]["action"] == "dismissed"
        assert entry["outcome_events"][0]["at"] is not None

    def test_replace_outcome_unknown_action_raises(self, ledger_db):
        from app.services.ledger import record_ai_call, replace_outcome

        entry_id = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        with pytest.raises(ValueError):
            replace_outcome(entry_id, {"action": "bogus"})

    def test_replace_outcome_none_entry_is_noop(self):
        from app.services.ledger import replace_outcome

        replace_outcome(None, {"action": "accepted"})  # no crash, no id


class TestResolveInformational:
    """DM2: informational deliveries (chat legs, letter, ask-canon) resolve their
    ledger row to ``accepted`` at delivery; a dismiss overrides last-write-wins."""

    def test_resolves_to_accepted(self, ledger_db):
        from app.services.ledger import record_ai_call, resolve_informational

        eid = record_ai_call(
            workflow="table.editor", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        resolve_informational(eid, "accepted")
        assert ledger_db.ledger_entries.find_one({"_id": eid})["outcome"] == "accepted"

    def test_dismiss_overrides_accepted_last_write_wins(self, ledger_db):
        from app.services.ledger import record_ai_call, resolve_informational

        eid = record_ai_call(
            workflow="review.letter", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        resolve_informational(eid, "accepted")
        resolve_informational(eid, "dismissed")
        entry = ledger_db.ledger_entries.find_one({"_id": eid})
        assert entry["outcome"] == "dismissed"           # last write wins
        assert len(entry["outcome_events"]) == 1         # replaced, not appended

    def test_none_id_is_a_noop(self):
        from app.services.ledger import resolve_informational

        resolve_informational(None, "accepted")          # no crash

    def test_unknown_action_raises(self, ledger_db):
        from app.services.ledger import record_ai_call, resolve_informational

        eid = record_ai_call(
            workflow="w", provider="sdk", model="m", prompt="p",
            system_prompt=None, response=_response(),
        )
        with pytest.raises(ValueError):
            resolve_informational(eid, "bogus")


class TestProjectTableCost:
    def test_sums_only_table_workflow_rows_for_project(self, ledger_db):
        from app.services.ledger import project_table_cost

        ledger_db.ledger_entries.insert_many([
            {"_id": "a", "project_id": "p1", "workflow": "table.editor", "cost_usd": 0.10},
            {"_id": "b", "project_id": "p1", "workflow": "table.writer", "cost_usd": 0.05},
            {"_id": "c", "project_id": "p1", "workflow": "table.editor", "cost_usd": None},
            # a non-table workflow for the same project — excluded
            {"_id": "d", "project_id": "p1", "workflow": "review.discuss", "cost_usd": 0.99},
            # a table workflow for a different project — excluded
            {"_id": "e", "project_id": "p2", "workflow": "table.editor", "cost_usd": 1.00},
        ])

        out = project_table_cost("p1")
        assert out["total_usd"] == pytest.approx(0.15)  # None treated as 0.0
        assert out["ai_calls"] == 3                     # a, b, c (provider calls)

    def test_empty_when_no_table_rows(self, ledger_db):
        from app.services.ledger import project_table_cost

        ledger_db.ledger_entries.insert_one(
            {"_id": "x", "project_id": "p1", "workflow": "concept.draft", "cost_usd": 0.5}
        )
        assert project_table_cost("p1") == {"total_usd": 0.0, "ai_calls": 0}


class TestProviderIntegration:
    def test_sdk_provider_chat_writes_ledger_entry(self, ledger_db):
        from tests.unit.test_anthropic_sdk_provider import FakeClient, FakeStreamCM, FakeMessage
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider

        provider = AnthropicSdkProvider(model="opus", client=FakeClient([FakeStreamCM(FakeMessage())]))
        provider.chat("hello", workflow="jazz.writer")

        entry = ledger_db.ledger_entries.find_one({"workflow": "jazz.writer"})
        assert entry is not None
        assert entry["provider"] == "sdk"
        assert entry["prompt"] == "hello"
        assert entry["output"] == "Hello from Claude"
        assert entry["input_tokens"] == 1000

    def test_sdk_provider_error_writes_ledger_entry(self, ledger_db):
        from tests.unit.test_anthropic_sdk_provider import FakeClient
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider

        provider = AnthropicSdkProvider(model="opus", client=FakeClient([RuntimeError("down")]))
        provider.chat("hello", workflow="jazz.editor")

        entry = ledger_db.ledger_entries.find_one({"workflow": "jazz.editor"})
        assert entry is not None
        assert entry["is_error"] is True
