"""Per-step response-schema registry parity (GW3.2 Component 2b, plan Task 7).

Each REGISTERED schema must (a) accept that step's known-good validator fixture
under ``jsonschema.validate`` and (b) be a flat structured-outputs object
(``additionalProperties: false`` + ``required``). Where the step's envelope
validator is cleanly callable on a dict, we also assert semantic PARITY: the
validator accepts the same good dict and rejects a known-bad one — proving the
schema guarantees SHAPE while the validator keeps enforcing SEMANTICS.

The good envelopes below are copied from each step's existing test fixture:
- pitches:   test_table_riff.py ``_pitches`` -> {"pitches":[{"label","text"}]}
- letter:    test_review_pipeline.py ``letter_json``
- comments:  test_review_pipeline.py ``comments_json`` / issue fixtures
- facts:     test_canon_extraction.py fact fixture
- flags:     test_continuity_gate.py ``_flag`` fixture

continuity.verify + canon.extraction validators need runtime context (a scoped
canon block / a live project), so for those two only the ``jsonschema.validate``
no-raise plus the structural assertion is checked — the semantic validators are
covered by their own test modules.
"""
from __future__ import annotations

import jsonschema
import pytest

from app.prompts.response_schemas import schema_for
from app.prompts.table_prompts import validate_riff_pitches_envelope
from app.services.review_pipeline import _validate_comments, _validate_letter


def _assert_structural(schema: dict) -> None:
    assert schema is not None
    assert schema["additionalProperties"] is False
    assert "required" in schema


def _assert_structural_union(schema: dict) -> None:
    """A top-level anyOf union whose every branch is itself structural."""
    assert schema is not None
    assert set(schema) == {"anyOf"}
    for branch in schema["anyOf"]:
        _assert_structural(branch)


# --- 1. table.riff.pitches ---------------------------------------------------


def test_pitches_schema_accepts_known_good():
    schema = schema_for("table.riff.pitches")
    good = {"pitches": [{"label": "Cooler open", "text": "Start on the tide."}]}
    _assert_structural(schema)
    jsonschema.validate(good, schema)  # must NOT raise
    # semantic parity: the envelope validator accepts the same good dict (it takes
    # a DICT, not a json string) and rejects a pitch missing its text.
    assert validate_riff_pitches_envelope(good)
    with pytest.raises(ValueError):
        validate_riff_pitches_envelope({"pitches": [{"label": "A"}]})


# --- 2. review.letter --------------------------------------------------------


def test_letter_schema_accepts_known_good():
    schema = schema_for("review.letter")
    good = {
        "letter_md": "Dear writer, this is working.",
        "scorecard": [{
            "dimension": "pacing", "score": 7,
            "anchor_sentence": "She walked slowly across the room.",
            "move_up": "Cut the walk.", "rule_ids": ["R-1"],
        }],
    }
    _assert_structural(schema)
    jsonschema.validate(good, schema)  # must NOT raise
    # semantic parity: validator accepts the good dict, rejects one missing letter_md.
    assert _validate_letter(good)["letter_md"] == good["letter_md"]
    with pytest.raises(ValueError):
        _validate_letter({"scorecard": good["scorecard"]})


def test_letter_scorecard_is_optional():
    """The letter validator reads ``scorecard`` with a default ([]) — a letter
    with no scorecard is legitimate and must validate against the schema too."""
    schema = schema_for("review.letter")
    jsonschema.validate({"letter_md": "Just the letter."}, schema)


# --- 3. review.comments ------------------------------------------------------


def test_comments_schema_accepts_known_good():
    schema = schema_for("review.comments")
    good = {"issues": [{
        "severity": "must", "dimension": "pacing", "summary": "drags",
        "quote": "walked slowly", "proposed_fix": "cut", "rule_ids": [],
    }]}
    _assert_structural(schema)
    jsonschema.validate(good, schema)  # must NOT raise
    # semantic parity: validator accepts the good dict (returns the issues list),
    # rejects a payload missing the issues key.
    assert _validate_comments(good) == good["issues"]
    with pytest.raises(ValueError):
        _validate_comments({})


def test_comments_strength_issue_omits_proposed_fix():
    """A "strength" issue legitimately omits proposed_fix (and rule_ids); the
    schema must not force those into ``required``."""
    schema = schema_for("review.comments")
    strength = {"issues": [{
        "severity": "strength", "dimension": "voice",
        "summary": "the opening line sings", "quote": "the tide went out",
    }]}
    jsonschema.validate(strength, schema)  # must NOT raise


def test_comments_voice_drift_issue_carries_contrast():
    """A ``voice_drift`` issue additionally carries ``contrast`` +
    ``contrast_anchor_id`` (FDD §2.8, the "reads AI-generic vs. this sounds like
    you" pairing — emitted by the model per review_prompts.py, consumed by
    _drift_contrast). Because the item schema is ``additionalProperties: false``,
    these fields MUST be declared or live structured outputs would suppress the
    contrast pairing — a silent product-behavior regression. Mirrors the
    ``drift_issue`` fixture in test_review_pipeline.py."""
    schema = schema_for("review.comments")
    drift = {"issues": [{
        "severity": "should", "dimension": "voice_drift",
        "summary": "reads AI-generic", "quote": "walked slowly",
        "contrast": "This sounds like you.", "contrast_anchor_id": "anc-1",
        "proposed_fix": "", "rule_ids": [],
    }]}
    jsonschema.validate(drift, schema)  # must NOT raise
    # semantic parity: the comments validator still accepts the drift issue as-is.
    assert _validate_comments(drift) == drift["issues"]


# --- 4. canon.extraction -----------------------------------------------------


def test_facts_schema_accepts_known_good():
    schema = schema_for("canon.extraction")
    good = {"facts": [{
        "entity_type": "character",
        "entity_name": "Mina Park",
        "text": "Mina Park has a nine-year-old daughter in Vancouver.",
        "importance": "normal",
        "effective_from": None,
        "quote": "photo of her nine-year-old daughter in Vancouver",
    }]}
    _assert_structural(schema)
    jsonschema.validate(good, schema)  # must NOT raise


def test_facts_schema_minimal_and_nameless_variants():
    """Per fact only ``text`` is required; a nameless (entity_name=null) fact and
    a text-only fact both validate (the extractor coerces every other field)."""
    schema = schema_for("canon.extraction")
    nameless = {"facts": [{
        "entity_type": "world_rule", "entity_name": None,
        "text": "The kill switch cascade is irreversible.",
        "importance": "critical",
        "quote": "the cascade cannot be undone",
    }]}
    text_only = {"facts": [{"text": "A durable fact with no other fields."}]}
    jsonschema.validate(nameless, schema)
    jsonschema.validate(text_only, schema)


# --- 5. continuity.verify ----------------------------------------------------


def test_flags_schema_accepts_known_good():
    schema = schema_for("continuity.verify")
    good = {"flags": [{
        "fact_id": "f-1",
        "draft_quote": "her ten-year-old son",
        "explanation": "The daughter's age and city contradict canon.",
        "severity": "clear",
    }]}
    _assert_structural(schema)
    jsonschema.validate(good, schema)  # must NOT raise


# --- intentional registry gaps (documented in response_schemas.py) -----------


def test_intentional_gaps_are_unregistered():
    # continuity.repair: returns PLAIN TEXT (the rewritten span), not an envelope.
    assert schema_for("continuity.repair") is None
    # (table.proposal WAS a gap pending a live anyOf spike — the Task-8 spike
    # confirmed API acceptance, so it is now registered; see the union tests.)


# --- 6. review.fix (GW3.2 Fable-review addition) ------------------------------
# The margin-note fix pass has a validator (review_pipeline._validate_fix) with a
# single clean shape {new_text} — spec §2 inventoried it, §4.2 dropped it; the
# registry resolves the inconsistency in favor of coverage. Semantics (no
# newline, no no-op vs the matched span) stay in the validator.


def test_fix_schema_accepts_known_good_and_deletion():
    from app.services.review_pipeline import _validate_fix

    schema = schema_for("review.fix")
    good = {"new_text": "The tide pulled the letters out with it."}
    _assert_structural(schema)
    jsonschema.validate(good, schema)  # must NOT raise
    # semantic parity: the validator accepts what the schema accepts
    assert _validate_fix(good, matched_text="old span") == good["new_text"]
    # an empty new_text is a legal deletion — schema must not forbid it
    jsonschema.validate({"new_text": ""}, schema)


def test_fix_validator_still_rejects_semantic_violations():
    from app.services.review_pipeline import _validate_fix

    with pytest.raises(ValueError):
        _validate_fix({"new_text": "a\nb"}, matched_text="x")   # newline
    with pytest.raises(ValueError):
        _validate_fix({"new_text": "same"}, matched_text="same")  # no-op


# --- 7. table.proposal union (registered after the Task-8 live spike) ---------
# The live API accepted a top-level anyOf format schema (spike evidence,
# scratch/gw32_live_evidence.json) — so the one workflow that carries TWO
# envelope shapes (span {label,new_text} / append {label,new_blocks}) registers
# the union. The mode validators still enforce the REQUEST-appropriate branch
# (a span request answered in append shape fails validation -> bounded retry,
# same as today).


def test_proposal_union_accepts_both_modes():
    schema = schema_for("table.proposal")
    _assert_structural_union(schema)
    jsonschema.validate({"label": "cut the hedge", "new_text": "The tide left."},
                        schema)
    jsonschema.validate({"label": "continue", "new_blocks": ["A new paragraph."]},
                        schema)


def test_proposal_union_rejects_shapeless_output():
    schema = schema_for("table.proposal")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"label": "x"}, schema)             # neither branch
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"new_text": 3, "label": "x"}, schema)  # wrong type
