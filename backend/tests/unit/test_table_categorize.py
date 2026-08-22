"""Tests for table_categorize (GW3 Phase 5, Task 3, Binding 5/6).

The best-effort Haiku call that maps a dismissal reason onto an EXISTING ledger
category (or blank — never invents one). Hardcoded haiku (not routed), ledgered
under ``table.categorize``. No billed calls — the provider is a fake.
"""

from unittest.mock import Mock

import mongomock
import pytest

from app.core.database import db
from app.services import ledger_categories_service as lcs
from app.services import table_categorize
from app.services.claude_cli_provider import ClaudeCliResponse


@pytest.fixture()
def cat_db():
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("categorize_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


class _Resp:
    def __init__(self, content, is_error=False, ledger_entry_id=None):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = ledger_entry_id


class _FakeHaiku:
    """Records call kwargs, ledgers the call like the real provider, returns a
    scripted response."""

    def __init__(self, content='{"category": "voice"}', is_error=False):
        self.content = content
        self.is_error = is_error
        self.calls = []

    def chat(self, prompt, system_prompt=None, workflow=None, project_id=None,
             allowed_tools=None, max_turns=None, **kwargs):
        self.calls.append({"prompt": prompt, "system_prompt": system_prompt,
                           "workflow": workflow, "project_id": project_id,
                           "allowed_tools": allowed_tools, "max_turns": max_turns})
        from app.services import ledger
        eid = ledger.record_ai_call(
            workflow=workflow, provider="sdk", model="claude-haiku-4-5",
            prompt=prompt, system_prompt=system_prompt,
            response=ClaudeCliResponse(content=self.content, is_error=self.is_error),
            project_id=project_id)
        return _Resp(self.content, self.is_error, ledger_entry_id=eid)


def _seed_row(cat_db, eid="row-1"):
    cat_db.ledger_entries.insert_one({
        "_id": eid, "workflow": "table.editor", "category": None,
        "outcome": None, "outcome_events": []})
    return eid


def _install(monkeypatch, fake):
    monkeypatch.setattr(table_categorize, "get_provider", lambda **k: fake)


def test_maps_reason_to_existing_category_and_ledgers(cat_db, monkeypatch):
    lcs.get_categories()
    eid = _seed_row(cat_db)
    fake = _FakeHaiku(content='{"category": "voice"}')
    _install(monkeypatch, fake)

    out = table_categorize.categorize_reason("proj-1", "the voice is off", eid)

    assert out == "voice"
    assert cat_db.ledger_entries.find_one({"_id": eid})["category"] == "voice"
    # the categorize call is itself ledgered under table.categorize
    assert cat_db.ledger_entries.find_one({"workflow": "table.categorize"}) is not None
    assert fake.calls[0]["workflow"] == "table.categorize"
    assert fake.calls[0]["allowed_tools"] == [] and fake.calls[0]["max_turns"] == 1


def test_prompt_lists_only_the_current_set_and_a_blank_option(cat_db, monkeypatch):
    lcs.get_categories()
    lcs.add_category("pacing")
    eid = _seed_row(cat_db)
    fake = _FakeHaiku()
    _install(monkeypatch, fake)

    table_categorize.categorize_reason("proj-1", "reason", eid)
    prompt = fake.calls[0]["prompt"]
    for c in lcs.get_categories():
        assert c in prompt                 # every current category is offered
    assert "blank" in prompt.lower()       # and the "or blank" instruction


def test_unknown_returned_value_coerced_to_none(cat_db, monkeypatch):
    lcs.get_categories()
    eid = _seed_row(cat_db)
    _install(monkeypatch, _FakeHaiku(content='{"category": "hallucinated_label"}'))

    out = table_categorize.categorize_reason("proj-1", "reason", eid)
    assert out is None
    assert cat_db.ledger_entries.find_one({"_id": eid})["category"] is None


def test_blank_answer_is_none(cat_db, monkeypatch):
    lcs.get_categories()
    eid = _seed_row(cat_db)
    _install(monkeypatch, _FakeHaiku(content='{"category": ""}'))
    assert table_categorize.categorize_reason("proj-1", "reason", eid) is None


def test_provider_error_returns_none_leaves_row_blank(cat_db, monkeypatch):
    lcs.get_categories()
    eid = _seed_row(cat_db)
    _install(monkeypatch, _FakeHaiku(content="err", is_error=True))
    assert table_categorize.categorize_reason("proj-1", "reason", eid) is None
    assert cat_db.ledger_entries.find_one({"_id": eid})["category"] is None


def test_null_entry_id_short_circuits_before_provider_call(cat_db, monkeypatch):
    """Bug fix (Group M): a null entry_id can never be annotated, so it must
    never trigger a paid haiku call — bail out before get_provider is even
    reached."""
    lcs.get_categories()
    mock_get_provider = Mock()
    monkeypatch.setattr(table_categorize, "get_provider", mock_get_provider)

    out = table_categorize.categorize_reason("proj-1", "some reason", None)

    assert out is None
    mock_get_provider.assert_not_called()


def test_hardcodes_haiku_model(cat_db, monkeypatch):
    lcs.get_categories()
    eid = _seed_row(cat_db)
    captured = {}

    def _spy(**k):
        captured.update(k)
        return _FakeHaiku()

    monkeypatch.setattr(table_categorize, "get_provider", _spy)
    table_categorize.categorize_reason("proj-1", "reason", eid)
    assert captured.get("model") == "haiku"   # Binding 6 — not routed
