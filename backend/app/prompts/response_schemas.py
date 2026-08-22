"""Per-workflow JSON response schemas (GW3.2 Component 2, docs plan 2026-07-18).

The SDK provider merges a workflow's schema into ``output_config.format`` so the
model returns validated structured output. The registry is keyed by the same
``workflow`` string the provider already threads through ``chat()`` (mirrors
``model_routing_service.MAX_TOKENS_BY_WORKFLOW``).

Structured outputs guarantee the *shape*; the existing envelope VALIDATORS are
kept and still run — they enforce the *semantics* structured outputs can't
(quote-must-match, ≤3 pitches, non-empty fields, value coercion) AND they are the
parser on the ``AI_PROVIDER=cli`` rollback path, which never sees ``output_config``.

Schema-authoring subset (spec §4.2 + the claude-api structured-outputs subset):
- every object sets ``"additionalProperties": false``;
- ``required`` lists ONLY the fields the validator/contract truly mandate —
  validator-optional fields stay optional so the known-good fixture validates;
- NO ``minLength``/``maxLength``/``minimum``/``maximum``/``minItems`` (unsupported;
  soft bounds like "≤3 pitches" / "score 1-10" stay in the validators);
- NO ``enum`` on value-constrained fields (entity_type, importance, severity):
  today the validators COERCE an out-of-range value to a default, so an enum would
  instead REJECT it and re-trigger the parse-retry we're eliminating. Plain
  ``{"type": "string"}`` + validator coercion preserves zero product-behavior change.

One workflow is DELIBERATELY NOT registered (plan Task-7 correction):
- ``continuity.repair`` — returns PLAIN TEXT (the rewritten span; the prompt says
  "Return only the rewritten span, no commentary"), not a JSON envelope, so there
  is no validator and no schema to author. Only ``continuity.verify`` produces the
  ``{flags}`` envelope.

``table.proposal`` registers a top-level ``anyOf`` UNION: span AND append
proposals both dispatch under this one workflow with structurally different
envelopes (span ``{label, new_text}`` vs append ``{label, new_blocks:[str]}``).
The Task-8 live spike (scratch/gw32_live_evidence.json) confirmed the API
accepts the top-level ``anyOf`` form. The mode validators still enforce the
REQUEST-appropriate branch — a span request answered in append shape fails
``_validate_proposal_envelope`` and takes the same bounded retry as today.
"""
from __future__ import annotations

from typing import Optional


def _string_array() -> dict:
    """A plain ``["str", ...]`` array property (rule_ids et al)."""
    return {"type": "array", "items": {"type": "string"}}


# --- table.riff.pitches ------------------------------------------------------
# Validator: table_prompts.validate_riff_pitches_envelope(data: dict)
#   -> {pitches: [{label, text}]}; each pitch needs a non-empty label + text
#   (non-emptiness + the ≤3 cap are soft bounds enforced only in the validator).
_PITCHES_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["pitches"],
    "properties": {
        "pitches": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["label", "text"],
                "properties": {
                    "label": {"type": "string"},
                    "text": {"type": "string"},
                },
            },
        },
    },
}


# --- review.letter -----------------------------------------------------------
# Validator: review_pipeline._validate_letter(data: dict) — root needs letter_md;
#   scorecard is optional (``data.get("scorecard", [])``). Each scorecard entry is
#   a ScoreEntry (models/review.py): dimension, score, anchor_sentence, move_up
#   required; rule_ids optional. score is a plain integer (the 1-10 bound is a
#   soft ScoreEntry constraint, NOT expressible / kept out of the schema).
_LETTER_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["letter_md"],
    "properties": {
        "letter_md": {"type": "string"},
        "scorecard": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["dimension", "score", "anchor_sentence", "move_up"],
                "properties": {
                    "dimension": {"type": "string"},
                    "score": {"type": "integer"},
                    "anchor_sentence": {"type": "string"},
                    "move_up": {"type": "string"},
                    "rule_ids": _string_array(),
                },
            },
        },
    },
}


# --- review.comments ---------------------------------------------------------
# Validator: review_pipeline._validate_comments(data: dict) only enforces that
#   ``issues`` is a list; per-item handling in _build_issues is best-effort. The
#   comments contract (review_prompts.py) mandates severity/dimension/summary/
#   quote per issue; proposed_fix ("or empty for a strength") and rule_ids are
#   optional. severity is a plain string (validated/coerced in _build_issues; no
#   enum, per the coercion rule above).
#   A ``voice_drift`` issue ADDITIONALLY carries ``contrast`` +
#   ``contrast_anchor_id`` (FDD §2.8 — the "reads AI-generic vs. this sounds like
#   you" pairing the model emits and _drift_contrast consumes). Because the item
#   is ``additionalProperties: false``, these two MUST be declared (optional) or
#   structured outputs would suppress them — silently killing the contrast
#   pairing. Optional properties can only permit, never suppress.
_COMMENTS_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["issues"],
    "properties": {
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "dimension", "summary", "quote"],
                "properties": {
                    "severity": {"type": "string"},
                    "dimension": {"type": "string"},
                    "summary": {"type": "string"},
                    "quote": {"type": "string"},
                    "proposed_fix": {"type": "string"},
                    "rule_ids": _string_array(),
                    # voice_drift-only, model-emitted (optional for every other
                    # dimension); string-or-null so an explicit null never rejects.
                    "contrast": {"type": ["string", "null"]},
                    "contrast_anchor_id": {"type": ["string", "null"]},
                },
            },
        },
    },
}


# --- canon.extraction --------------------------------------------------------
# Validator: the inline parse + per-fact coercion in canon_extraction.extract_facts
#   -> {facts: [...]}; per fact only ``text`` is truly required (a fact without
#   prose text is skipped). entity_type/importance are coerced to a default enum
#   value (so plain strings, no enum); entity_name is string-or-null; effective_from
#   is integer-or-null; quote is coerced to "" when absent/non-string.
_FACTS_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["facts"],
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text"],
                "properties": {
                    "entity_type": {"type": "string"},
                    "entity_name": {"type": ["string", "null"]},
                    "text": {"type": "string"},
                    "importance": {"type": "string"},
                    "effective_from": {"type": ["integer", "null"]},
                    "quote": {"type": "string"},
                },
            },
        },
    },
}


# --- table.proposal (anyOf union — span | append) ----------------------------
# Validators: table_proposals._validate_proposal_envelope (span; also enforces
#   new_text != matched span) / _validate_append_envelope (append; non-empty
#   string blocks). One workflow id, two request modes -> a top-level anyOf
#   whose branches are each flat structural objects (live-API acceptance
#   verified by the Task-8 spike).
_PROPOSAL_SPAN_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["label", "new_text"],
    "properties": {
        "label": {"type": "string"},
        "new_text": {"type": "string"},
    },
}

_PROPOSAL_APPEND_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["label", "new_blocks"],
    "properties": {
        "label": {"type": "string"},
        "new_blocks": {"type": "array", "items": {"type": "string"}},
    },
}

_PROPOSAL_UNION_SCHEMA: dict = {
    "anyOf": [_PROPOSAL_SPAN_SCHEMA, _PROPOSAL_APPEND_SCHEMA],
}


# --- review.fix --------------------------------------------------------------
# Validator: review_pipeline._validate_fix(data, matched_text) -> str; the shape
#   is a single required ``new_text`` string. Empty string is a LEGAL deletion.
#   The semantic constraints (no newline chars, must differ from the matched
#   span) stay in the validator — they reference the request's matched_text,
#   which a static schema can't see. (Spec §2 inventoried _validate_fix among
#   the envelope validators; §4.2's schema list dropped it — Fable review
#   resolved the inconsistency in favor of registering it.)
_FIX_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["new_text"],
    "properties": {
        "new_text": {"type": "string"},
    },
}


# --- continuity.verify -------------------------------------------------------
# Validator: continuity_gate._validate_flags -> {flags: [...]}; the contract +
#   fixture supply all four per-flag fields. severity is a plain string (the
#   validator coerces anything != "clear" to "ambiguous"; no enum).
_FLAGS_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["flags"],
    "properties": {
        "flags": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["fact_id", "draft_quote", "explanation", "severity"],
                "properties": {
                    "fact_id": {"type": "string"},
                    "draft_quote": {"type": "string"},
                    "explanation": {"type": "string"},
                    "severity": {"type": "string"},
                },
            },
        },
    },
}


RESPONSE_SCHEMAS: dict[str, dict] = {
    "table.riff.pitches": _PITCHES_SCHEMA,
    "review.letter": _LETTER_SCHEMA,
    "review.comments": _COMMENTS_SCHEMA,
    "review.fix": _FIX_SCHEMA,
    "table.proposal": _PROPOSAL_UNION_SCHEMA,
    "canon.extraction": _FACTS_SCHEMA,
    "continuity.verify": _FLAGS_SCHEMA,
    # "continuity.repair" is intentionally absent — plain-text output, no
    # envelope (see the module docstring).
}


def schema_for(workflow: Optional[str]) -> Optional[dict]:
    """Return the JSON schema registered for ``workflow``, or None."""
    return RESPONSE_SCHEMAS.get(workflow) if workflow else None
