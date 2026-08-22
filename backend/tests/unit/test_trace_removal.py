"""Task 6 (DM5): the legacy AI-call trace tooling is gone, but the CLI provider
STILL ledgers every call (Binding 9 — the ledger write path is unchanged) and the
generation-timing endpoint is retired.
"""

import importlib

import mongomock
import pytest

from app.core.database import db


def test_trace_reviewer_module_is_gone():
    with pytest.raises(ImportError):   # ModuleNotFoundError is an ImportError subclass
        importlib.import_module("tools.trace_reviewer")


def test_cli_provider_has_record_ledger_not_log_trace():
    from app.services.claude_cli_provider import ClaudeCliProvider

    # the split (Binding 9): the ledger write survives under its new name; the
    # JSONL-tracing method is gone.
    assert hasattr(ClaudeCliProvider, "_record_ledger")
    assert not hasattr(ClaudeCliProvider, "_log_trace")


def test_cli_provider_still_records_a_ledger_row():
    """Binding 9: deleting the traces.jsonl write must NOT silence the CLI
    provider's ledger write — the ONLY ledger row on the AI_PROVIDER=cli rollback
    path. Recording it is what the DM5 split must preserve."""
    from app.services.claude_cli_provider import ClaudeCliProvider, ClaudeCliResponse

    orig_client, orig_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("cli_ledger_test_db")
    try:
        provider = ClaudeCliProvider(model="opus", effort="high")
        resp = ClaudeCliResponse(content="hi", is_error=False)
        provider._record_ledger("p", "s", resp, "review.letter", "proj-1", "job-1")

        entry = db.db.ledger_entries.find_one({"workflow": "review.letter"})
        assert entry is not None
        assert entry["provider"] == "cli"
        assert entry["effort"] == "high"
        assert resp.ledger_entry_id == entry["_id"]
    finally:
        db.client, db.db = orig_client, orig_db


def test_log_duration_endpoint_is_gone(test_client, mock_db):
    resp = test_client.post(
        "/agents/log-duration",
        json={"project_id": "p", "activity": "a", "duration_seconds": 1.0},
    )
    assert resp.status_code == 404


def test_request_tracer_and_export_are_untouched():
    """Binding 9 OUT-of-scope guard: core/tracing.py (the HTTP request tracer) is a
    DIFFERENT mechanism and must still import; export_traces.py must still exist."""
    from pathlib import Path

    import app.core.config as _cfg

    assert importlib.import_module("app.core.tracing") is not None
    export_traces = Path(_cfg.__file__).resolve().parents[2] / "scripts" / "export_traces.py"
    assert export_traces.exists()
