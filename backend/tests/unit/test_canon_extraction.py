"""Tests for canon extraction (Phase 3, Task 4 — canon-system plan §4 C2).

Extraction turns an APPROVED artifact into PROPOSED canon facts in the review
queue. The provider is MOCKED throughout — zero billed calls. Every quote is
validated verbatim against the source; a non-matching quote flags the fact
(quote_verified=False) but never drops it. Nothing here ever auto-approves.
"""

import json
from unittest.mock import patch

import mongomock
import pytest

from app.core.database import db
from app.models.canon import FactStatus, SourceKind


PID = "proj-extract-1"


# --- fakes -------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, content: str, is_error: bool = False, ledger_entry_id=None):
        self.content = content
        self.is_error = is_error
        self.ledger_entry_id = ledger_entry_id


class _FakeProvider:
    """Scripted provider — records calls, returns a fixed JSON string."""

    def __init__(self, content: str, is_error: bool = False, ledger_entry_id=None):
        self._content = content
        self._is_error = is_error
        self._ledger_entry_id = ledger_entry_id
        self.calls: list = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeResponse(self._content, self._is_error, self._ledger_entry_id)


@pytest.fixture()
def canon_db():
    """Point the global db at a fresh mongomock database."""
    original_client, original_db = db.client, db.db
    db.client = mongomock.MongoClient()
    db.db = db.client.get_database("canon_extract_test_db")
    yield db.db
    db.client, db.db = original_client, original_db


def _facts_json(*facts) -> str:
    return json.dumps({"facts": list(facts)})


def _patch_provider(content: str, is_error: bool = False,
                    ledger_entry_id=None) -> _FakeProvider:
    """Install a scripted provider into canon_extraction. Returns the fake."""
    fake = _FakeProvider(content, is_error, ledger_entry_id)
    patcher = patch("app.services.canon_extraction.get_provider", return_value=fake)
    patcher.start()
    return fake, patcher


# --- direct extraction behavior ---------------------------------------------


def test_extraction_returns_proposed_facts_with_verbatim_quotes(canon_db):
    from app.services import canon_extraction, canon_service

    source = "Mina Park keeps a photo of her nine-year-old daughter in Vancouver."
    content = _facts_json(
        {
            "entity_type": "character",
            "entity_name": "Mina Park",
            "text": "Mina Park has a nine-year-old daughter in Vancouver.",
            "importance": "normal",
            "effective_from": None,
            "quote": "photo of her nine-year-old daughter in Vancouver",
        },
    )
    _fake, patcher = _patch_provider(content)
    try:
        proposed = canon_extraction.extract_facts(
            PID, source, "concept:abc", SourceKind.CONCEPT
        )
    finally:
        patcher.stop()

    assert len(proposed) == 1
    fact = proposed[0]
    assert fact["status"] == FactStatus.PROPOSED.value
    assert fact["quote_verified"] is True
    assert fact["source"]["kind"] == SourceKind.CONCEPT.value
    assert fact["source"]["quote"] == "photo of her nine-year-old daughter in Vancouver"
    # actually in the queue
    queue = canon_service.list_proposed(PID)
    assert [f["id"] for f in queue] == [fact["id"]]


def test_extraction_fact_with_nonmatching_quote_is_flagged_not_dropped(canon_db):
    from app.services import canon_extraction, canon_service

    source = "The kill switch cascade is irreversible."
    content = _facts_json(
        {
            "entity_type": "world_rule",
            "entity_name": None,
            "text": "The kill switch cascade is irreversible.",
            "importance": "critical",
            "quote": "this phrase never appears in the source at all",
        },
    )
    _fake, patcher = _patch_provider(content)
    try:
        proposed = canon_extraction.extract_facts(
            PID, source, "chapter:1", SourceKind.DRAFT
        )
    finally:
        patcher.stop()

    # flagged, NOT dropped
    assert len(proposed) == 1
    assert proposed[0]["quote_verified"] is False
    queue = canon_service.list_proposed(PID)
    assert len(queue) == 1
    assert queue[0]["quote_verified"] is False


def test_extraction_never_auto_approves(canon_db):
    from app.services import canon_extraction, canon_service

    source = "Vera betrayed the crew at the airlock."
    # Model returns garbage "status": "approved" — extraction must ignore it.
    content = _facts_json(
        {
            "entity_type": "timeline_event",
            "entity_name": "Vera",
            "text": "Vera betrayed the crew at the airlock.",
            "importance": "critical",
            "quote": "Vera betrayed the crew at the airlock",
            "status": "approved",
        },
        {
            "entity_type": "character",
            "entity_name": "Vera",
            "text": "Vera is a saboteur.",
            "importance": "normal",
            "quote": "betrayed the crew",
            "status": "approved",
        },
    )
    _fake, patcher = _patch_provider(content)
    try:
        proposed = canon_extraction.extract_facts(
            PID, source, "chapter:2", SourceKind.DRAFT
        )
    finally:
        patcher.stop()

    assert len(proposed) == 2
    assert all(f["status"] == FactStatus.PROPOSED.value for f in proposed)
    assert canon_service.list_approved(PID) == []


# --- GW3.6 slice 1a: canon.extraction must not embed/propagate a leaked bare
# ObjectId (defense in depth downstream of the citation strip) ---

def test_extraction_source_text_is_sanitized_of_bare_objectid(canon_db):
    """A leaked bare [<24-hex>] riding in the source prose must be scrubbed BEFORE
    it reaches the SOURCE(...) block of the extraction prompt."""
    from app.services import canon_extraction

    leaked = "69c606f3f726387a8df063e8"
    source = f"The kill switch is irreversible [{leaked}] per the rule."
    content = _facts_json()  # no facts needed; we inspect the prompt
    fake, patcher = _patch_provider(content)
    try:
        canon_extraction.extract_facts(PID, source, "chapter:1", SourceKind.DRAFT)
    finally:
        patcher.stop()

    sent_prompt = fake.calls[0]["prompt"]
    assert leaked not in sent_prompt, f"bare ObjectId reached the prompt: {sent_prompt!r}"


def test_extraction_skips_fact_whose_text_is_only_a_bare_objectid(canon_db):
    from app.services import canon_extraction, canon_service

    source = "Some ordinary prose to extract from."
    content = _facts_json(
        {"entity_type": "other", "entity_name": None,
         "text": "[69c606f3f726387a8df063e8]", "importance": "normal", "quote": ""},
    )
    _fake, patcher = _patch_provider(content)
    try:
        proposed = canon_extraction.extract_facts(
            PID, source, "chapter:1", SourceKind.DRAFT)
    finally:
        patcher.stop()

    assert proposed == []
    assert canon_service.list_proposed(PID) == []


def test_extraction_quote_that_is_only_a_bare_objectid_is_dropped_fact_survives(canon_db):
    from app.services import canon_extraction

    source = "Mina keeps a photo of her daughter."
    content = _facts_json(
        {"entity_type": "character", "entity_name": "Mina",
         "text": "Mina has a daughter.", "importance": "normal",
         "quote": "69c606f3f726387a8df063e8"},
    )
    _fake, patcher = _patch_provider(content)
    try:
        proposed = canon_extraction.extract_facts(
            PID, source, "chapter:1", SourceKind.DRAFT)
    finally:
        patcher.stop()

    assert len(proposed) == 1
    assert proposed[0]["source"]["quote"] == ""  # ObjectId-only quote dropped
    assert proposed[0]["quote_verified"] is False


def test_extraction_malformed_response_raises_not_silent_empty(canon_db):
    from app.services import canon_extraction

    _fake, patcher = _patch_provider("I could not find any facts, sorry!")
    try:
        with pytest.raises(ValueError):
            canon_extraction.extract_facts(PID, "text", "concept:x", SourceKind.CONCEPT)
    finally:
        patcher.stop()


def test_extraction_valid_json_without_facts_key_raises(canon_db):
    """Valid JSON that omits the 'facts' key is a contract violation — it must
    raise, not silently read as zero facts (indistinguishable from a clean
    extraction, and billed)."""
    from app.services import canon_extraction

    _fake, patcher = _patch_provider('{"entities": [], "notes": "done"}')
    try:
        with pytest.raises(ValueError):
            canon_extraction.extract_facts(PID, "text", "concept:x", SourceKind.CONCEPT)
    finally:
        patcher.stop()


def test_extraction_empty_facts_list_is_honest_zero(canon_db):
    """`{"facts": []}` is a legitimate zero-extraction: returns [] and queues
    nothing — no error."""
    from app.services import canon_extraction, canon_service

    _fake, patcher = _patch_provider('{"facts": []}')
    try:
        proposed = canon_extraction.extract_facts(
            PID, "text", "concept:x", SourceKind.CONCEPT
        )
    finally:
        patcher.stop()

    assert proposed == []
    assert canon_service.list_proposed(PID) == []


def test_extraction_bad_fact_fields_skip_only_that_fact(canon_db):
    """Per-fact resilience must survive ANY malformed field type from the model
    (non-string text/quote/entity_name), not just ValueError: the bad fact is
    skipped (or its optional fields coerced), the rest of the billed batch is
    still proposed."""
    from app.services import canon_extraction, canon_service

    source = "Mina Park has a scar on her left hand from the reactor fire."
    content = _facts_json(
        {   # fully valid — must survive
            "entity_type": "character",
            "entity_name": "Mina Park",
            "text": "Mina Park has a scar on her left hand.",
            "importance": "normal",
            "quote": "scar on her left hand",
        },
        {   # non-string text — essential field, fact skipped
            "entity_type": "character",
            "entity_name": "Mina Park",
            "text": 123,
            "quote": "scar",
        },
        {   # non-string quote — coerced to unverified, fact kept
            "entity_type": "character",
            "entity_name": "Mina Park",
            "text": "The reactor fire happened years ago.",
            "quote": {"not": "a string"},
        },
        {   # non-string entity_name — coerced to None, fact kept
            "entity_type": "character",
            "entity_name": {"not": "a string"},
            "text": "The scar never fully healed.",
            "quote": "scar",
        },
    )
    _fake, patcher = _patch_provider(content)
    try:
        proposed = canon_extraction.extract_facts(
            PID, source, "chapter:9", SourceKind.DRAFT
        )
    finally:
        patcher.stop()

    texts = {f["text"] for f in proposed}
    assert "Mina Park has a scar on her left hand." in texts
    assert "The reactor fire happened years ago." in texts
    assert "The scar never fully healed." in texts
    assert len(proposed) == 3  # the text=123 fact was skipped, nothing raised

    by_text = {f["text"]: f for f in proposed}
    assert by_text["Mina Park has a scar on her left hand."]["quote_verified"] is True
    assert by_text["The reactor fire happened years ago."]["quote_verified"] is False
    assert by_text["The scar never fully healed."]["entity_name"] is None
    assert len(canon_service.list_proposed(PID)) == 3


def test_extraction_provider_error_raises(canon_db):
    from app.services import canon_extraction

    _fake, patcher = _patch_provider("boom", is_error=True)
    try:
        with pytest.raises(RuntimeError):
            canon_extraction.extract_facts(PID, "text", "concept:x", SourceKind.CONCEPT)
    finally:
        patcher.stop()


def test_extraction_passes_ledger_attribution(canon_db):
    from app.services import canon_extraction

    content = _facts_json(
        {"entity_type": "other", "text": "A fact.", "quote": "A fact."}
    )
    fake, patcher = _patch_provider(content)
    try:
        canon_extraction.extract_facts(
            PID, "A fact.", "concept:z", SourceKind.CONCEPT, job_id="job-9"
        )
    finally:
        patcher.stop()

    assert fake.calls, "provider was never called"
    call = fake.calls[0]
    assert call["project_id"] == PID
    assert call["job_id"] == "job-9"
    assert call["workflow"] == "canon.extraction"


def test_extraction_stamps_ledger_entry_id_on_proposed_facts(canon_db):
    """Every fact born from an extraction call carries that call's
    ledger_entry_id, so approving/rejecting it can record the outcome back on
    the ledger entry (roadmap Phase-3 criterion 5)."""
    from app.services import canon_extraction, canon_service

    source = "Mina Park keeps a photo of her daughter."
    content = _facts_json(
        {"entity_type": "character", "entity_name": "Mina Park",
         "text": "Mina Park has a daughter.", "quote": "photo of her daughter"},
        {"entity_type": "character", "entity_name": "Mina Park",
         "text": "Mina Park keeps a photo.", "quote": "keeps a photo"},
    )
    _fake, patcher = _patch_provider(content, ledger_entry_id="led-extract")
    try:
        proposed = canon_extraction.extract_facts(
            PID, source, "concept:led", SourceKind.CONCEPT
        )
    finally:
        patcher.stop()

    assert len(proposed) == 2
    assert all(f["ledger_entry_id"] == "led-extract" for f in proposed)
    # persisted on the queued docs, not just the return value
    assert all(f["ledger_entry_id"] == "led-extract"
               for f in canon_service.list_proposed(PID))
