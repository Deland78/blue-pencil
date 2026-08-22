"""Prompt-builder tests for voice-anchor injection (Phase 5, Task V2).

These are pure string tests — no db, no provider. They pin two things:

1. When approved anchors are present, both the letter and comments prompts carry
   an id-prefixed exemplar block, and the comments prompt gains the voice-drift
   instruction (with the ``contrast``/``contrast_anchor_id`` contract).
2. With NO anchors, the prompts (and the comments system contract) are
   byte-identical to Phase 2 — no exemplar block, no ``voice_drift`` mention.
   Zero approved anchors ⇒ no contrast basis ⇒ no drift dimension invented.
"""
from __future__ import annotations

from app.prompts.review_prompts import build_comments_prompt, build_letter_prompt

MANUSCRIPT = "¶1  She walked slowly across the room."
ANCHORS = [
    {"id": "anc-1", "text": "The rain came sideways, mean and personal.",
     "digest": "punchy, weather-as-mood"},
    {"id": "anc-2", "text": "He counted the ceiling tiles like a prison sentence.",
     "digest": ""},
]


def test_letter_and_comments_prompts_include_anchor_exemplars():
    _, l_msgs = build_letter_prompt(MANUSCRIPT, [], [], "house-editor", anchors=ANCHORS)
    _, c_msgs = build_comments_prompt(MANUSCRIPT, [], [], anchors=ANCHORS)
    letter = l_msgs[-1]["content"]
    comments = c_msgs[-1]["content"]

    for prompt in (letter, comments):
        # id-prefixed exemplar text on BOTH surfaces (one shared format)
        assert "anc-1" in prompt
        assert "The rain came sideways, mean and personal." in prompt
        assert "anc-2" in prompt
        assert "He counted the ceiling tiles like a prison sentence." in prompt
        # the digest annotates the exemplar when present
        assert "punchy, weather-as-mood" in prompt


def test_comments_prompt_includes_drift_instruction_with_anchors():
    _, c_msgs = build_comments_prompt(MANUSCRIPT, [], [], anchors=ANCHORS)
    comments = c_msgs[-1]["content"]
    assert "voice_drift" in comments
    assert "contrast_anchor_id" in comments
    assert "contrast" in comments


def test_letter_prompt_without_anchors_unchanged():
    """The default (no anchors) path must be byte-identical to Phase 2 — passing
    anchors=None or omitting it or passing [] all yield the SAME string, and none
    carries a voice exemplar block."""
    base = build_letter_prompt(MANUSCRIPT, [], [])[1][-1]["content"]
    none_arg = build_letter_prompt(MANUSCRIPT, [], [], anchors=None)[1][-1]["content"]
    empty = build_letter_prompt(MANUSCRIPT, [], [], anchors=[])[1][-1]["content"]
    assert base == none_arg == empty
    assert "anchor exemplar" not in base
    assert "voice_drift" not in base


def test_comments_prompt_without_anchors_unchanged():
    """The comments prompt is byte-identical without anchors, and — crucially —
    emits NO drift instruction (no anchors ⇒ no contrast basis ⇒ honest silence)."""
    base = build_comments_prompt(MANUSCRIPT, [], [])[1][-1]["content"]
    none_arg = build_comments_prompt(MANUSCRIPT, [], [], anchors=None)[1][-1]["content"]
    empty = build_comments_prompt(MANUSCRIPT, [], [], anchors=[])[1][-1]["content"]
    assert base == none_arg == empty
    assert "voice_drift" not in base
    assert "anchor exemplar" not in base


def test_comments_system_contract_unchanged_by_anchors():
    """The system prompt (the JSON contract) is untouched — the drift fields live
    in the user turn only, so the zero-anchor system prompt is identical."""
    sys_none, _ = build_comments_prompt(MANUSCRIPT, [], [])
    sys_anchored, _ = build_comments_prompt(MANUSCRIPT, [], [], anchors=ANCHORS)
    assert sys_none == sys_anchored
