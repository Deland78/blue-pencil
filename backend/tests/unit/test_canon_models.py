"""Unit tests for canon fact models (Story Bible 2.0).

Model-level tests only. Slug normalization is a service concern (Task 2) and
is not tested or implemented here.
"""
import pytest
from pydantic import ValidationError

from app.models.canon import (
    CanonAnswer,
    CanonFact,
    ContinuityFlag,
    ContinuityReport,
    EntityType,
    FactSource,
    FactStatus,
    SourceKind,
)


def _make_source(**overrides) -> FactSource:
    defaults = dict(kind=SourceKind.MANUAL, ref="manual:1", quote="")
    defaults.update(overrides)
    return FactSource(**defaults)


class TestCanonFactTextValidation:
    def test_canon_fact_rejects_json_blob_text(self):
        with pytest.raises(ValidationError):
            CanonFact(
                project_id="p1",
                entity_type=EntityType.WORLD_RULE,
                text='{"rule": "no clones"}',
                source=_make_source(),
            )

    def test_canon_fact_rejects_empty_text(self):
        with pytest.raises(ValidationError):
            CanonFact(
                project_id="p1",
                entity_type=EntityType.WORLD_RULE,
                text="",
                source=_make_source(),
            )

    def test_canon_fact_rejects_whitespace_only_text(self):
        with pytest.raises(ValidationError):
            CanonFact(
                project_id="p1",
                entity_type=EntityType.WORLD_RULE,
                text="    ",
                source=_make_source(),
            )

    def test_canon_fact_strips_text_whitespace(self):
        fact = CanonFact(
            project_id="p1",
            entity_type=EntityType.CHARACTER,
            text="  Mina has green eyes.  ",
            source=_make_source(),
        )
        assert fact.text == "Mina has green eyes."


class TestFactSourceQuoteClipping:
    def test_quote_longer_than_400_chars_is_clipped(self):
        long_quote = "x" * 500
        source = _make_source(quote=long_quote)
        assert len(source.quote) == 400
        assert source.quote == "x" * 400

    def test_quote_under_400_chars_is_unchanged(self):
        quote = "a short quote"
        source = _make_source(quote=quote)
        assert source.quote == quote


class TestCanonFactDefaults:
    def test_defaults(self):
        fact = CanonFact(
            project_id="p1",
            entity_type=EntityType.CHARACTER,
            text="Mina Park is the protagonist.",
            source=_make_source(),
        )
        assert fact.status == FactStatus.PROPOSED
        assert isinstance(fact.id, str)
        assert len(fact.id) == 32
        # 32-char hex id (uuid4().hex)
        int(fact.id, 16)
        assert fact.created_at.tzinfo is not None
        assert fact.decided_at is None

    def test_enum_roundtrip_via_model_dump(self):
        fact = CanonFact(
            project_id="p1",
            entity_type=EntityType.CHARACTER,
            text="Mina Park is the protagonist.",
            source=_make_source(kind=SourceKind.CONCEPT),
        )
        dumped = fact.model_dump(mode="json")
        assert dumped["entity_type"] == "character"
        assert dumped["status"] == "proposed"
        assert dumped["importance"] == "normal"
        assert dumped["source"]["kind"] == "concept"


class TestContinuityReportDefaults:
    def test_defaults_are_empty_lists(self):
        report = ContinuityReport(facts_checked=3)
        assert report.flags == []
        assert report.repairs_applied == []
        assert report.ambiguous == []

    def test_mutable_default_not_shared_between_instances(self):
        report_a = ContinuityReport(facts_checked=1)
        report_b = ContinuityReport(facts_checked=2)
        report_a.flags.append(
            ContinuityFlag(
                fact_id="f1",
                fact_text="text",
                draft_quote="quote",
                explanation="explanation",
            )
        )
        assert report_a.flags is not report_b.flags
        assert report_b.flags == []
        assert report_a.repairs_applied is not report_b.repairs_applied
        assert report_a.ambiguous is not report_b.ambiguous


class TestCanonAnswer:
    def test_construct(self):
        answer = CanonAnswer(
            answer="Mina has green eyes.",
            cited_fact_ids=["abc123"],
            in_canon=True,
        )
        assert answer.in_canon is True
        assert answer.cited_fact_ids == ["abc123"]
