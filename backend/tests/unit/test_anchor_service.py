"""Unit tests for anchor resolution (Phase 2, Task 2).

``resolve_anchor`` locates a model-supplied verbatim ``quote`` inside a
reviewed version's blocks. The load-bearing invariant is that returned
``start``/``end`` are offsets into the block's RAW text and
``block.text[start:end] == matched_text`` always holds — even when the
fuzzy pass matched on a normalized (whitespace/smart-quote collapsed)
projection of the text.
"""
from __future__ import annotations

from app.models.review import IssueAnchor
from app.services.anchor_service import resolve_anchor


def _block(text: str, block_id: str = "a" * 12, type_: str = "paragraph") -> dict:
    return {"id": block_id, "type": type_, "origin": "writer", "text": text}


def test_exact_match_single_block():
    blocks = [_block("The quick brown fox jumps over the lazy dog.")]
    anchor = resolve_anchor("brown fox jumps", blocks)
    assert anchor is not None
    assert anchor.block_id == "a" * 12
    assert anchor.matched_text == "brown fox jumps"
    assert blocks[0]["text"][anchor.start:anchor.end] == "brown fox jumps"


def test_whitespace_fuzzy_match_maps_raw_offsets():
    # Block text has a double space AND a newline inside the span the quote
    # covers; the quote uses single spaces. The fuzzy pass must map the
    # normalized match back to raw offsets so matched_text is the RAW slice.
    raw = "She paused.  The  rain\nfell hard on the tin roof."
    blocks = [_block(raw)]
    anchor = resolve_anchor("The rain fell hard", blocks)
    assert anchor is not None
    # Raw slice must contain the irregular whitespace, NOT the collapsed quote.
    assert anchor.matched_text == "The  rain\nfell hard"
    assert raw[anchor.start:anchor.end] == anchor.matched_text
    assert anchor.matched_text != "The rain fell hard"


def test_smart_quote_normalization_matches():
    # Block uses curly quotes + apostrophe; model quote uses straight ones.
    raw = "“It’s over,” she said."
    blocks = [_block(raw)]
    anchor = resolve_anchor('"It\'s over,"', blocks)
    assert anchor is not None
    assert raw[anchor.start:anchor.end] == anchor.matched_text
    # Raw slice keeps the original curly characters.
    assert anchor.matched_text == "“It’s over,”"


def test_dash_and_ellipsis_normalization_matches():
    raw = "He waited—then, slowly… it began."
    blocks = [_block(raw)]
    anchor = resolve_anchor("waited-then, slowly... it began", blocks)
    assert anchor is not None
    assert raw[anchor.start:anchor.end] == anchor.matched_text


def test_no_match_returns_none():
    blocks = [_block("Nothing here resembles the quote at all.")]
    assert resolve_anchor("a completely absent phrase", blocks) is None


def test_multi_block_quote_returns_none():
    # Quote = tail of block A + head of block B; v1 does not span blocks.
    blocks = [
        _block("The door closed behind her.", block_id="b" * 12),
        _block("She never looked back once.", block_id="c" * 12),
    ]
    anchor = resolve_anchor("behind her. She never", blocks)
    assert anchor is None


def test_ambiguous_match_across_blocks_returns_none():
    # The SAME verbatim quote in two different blocks is AMBIGUOUS: an issue
    # carries only a quote (never a block id), so the backend cannot know which
    # block the model meant. Silently anchoring the first — which may be a
    # writer-owned block earlier in the document — lets a manually-accepted fix
    # splice an ai_edit into the wrong passage and re-attribute the writer's
    # prose (the confirmed attribution defect). Bucket it as a general note
    # (None) instead. (Regression of the earlier "first position wins" design.)
    blocks = [
        _block("echo somewhere here", block_id="d" * 12),
        _block("echo somewhere else", block_id="e" * 12),
    ]
    assert resolve_anchor("echo somewhere", blocks) is None


def test_repeated_quote_within_single_block_anchors_first():
    # A quote repeated inside ONE block (and absent from every other block) is
    # NOT ambiguous about which block it belongs to — anchor the first
    # occurrence in that block, as before.
    blocks = [
        _block("echo and echo again", block_id="d" * 12),
        _block("nothing to see here", block_id="e" * 12),
    ]
    anchor = resolve_anchor("echo", blocks)
    assert anchor is not None
    assert anchor.block_id == "d" * 12
    assert anchor.start == 0
    assert anchor.end == 4
    assert anchor.matched_text == "echo"


def test_ambiguous_match_via_fuzzy_returns_none():
    # Exact search misses (curly quotes) but the normalized quote matches two
    # blocks — still ambiguous, still None. The single-match rule holds on the
    # fuzzy pass too.
    blocks = [
        _block("He said “well then” and left.", block_id="d" * 12),
        _block("She said “well then” and stayed.", block_id="e" * 12),
    ]
    assert resolve_anchor('"well then"', blocks) is None


def test_empty_quote_returns_none():
    blocks = [_block("Some real content.")]
    assert resolve_anchor("", blocks) is None
    assert resolve_anchor("   \n\t  ", blocks) is None


def test_quote_equals_entire_block_text():
    raw = "A whole block, verbatim."
    blocks = [_block(raw)]
    anchor = resolve_anchor(raw, blocks)
    assert anchor is not None
    assert anchor.start == 0
    assert anchor.end == len(raw)
    assert anchor.matched_text == raw


def test_unicode_text_matches_and_slices_raw():
    raw = "Café naïve résumé cliché."
    blocks = [_block(raw)]
    anchor = resolve_anchor("naïve résumé", blocks)
    assert anchor is not None
    assert raw[anchor.start:anchor.end] == anchor.matched_text
    assert anchor.matched_text == "naïve résumé"


def test_none_text_block_before_match_is_skipped():
    # Legacy-Mongo shape: text=None (key present, value None). One dirty block
    # must not poison anchoring for the whole review.
    blocks = [
        {"id": "0" * 12, "type": "paragraph", "origin": "writer", "text": None},
        _block("The target phrase lives here.", block_id="1" * 12),
    ]
    anchor = resolve_anchor("target phrase", blocks)
    assert anchor is not None
    assert anchor.block_id == "1" * 12
    assert blocks[1]["text"][anchor.start:anchor.end] == "target phrase"


def test_all_none_text_blocks_return_none():
    blocks = [
        {"id": "2" * 12, "type": "paragraph", "origin": "writer", "text": None},
        {"id": "3" * 12, "type": "paragraph", "origin": "writer", "text": None},
    ]
    assert resolve_anchor("anything", blocks) is None


def test_exact_match_in_later_block_beats_fuzzy_in_earlier():
    # Cross-pass precedence is deliberate: an exact hit anywhere in the
    # document outranks a fuzzy (normalized) hit in an earlier block —
    # confidence over document order.
    blocks = [
        _block("“Hello,” he said.", block_id="h" * 12),   # fuzzy-only match
        _block('"Hello," he said.', block_id="i" * 12),   # exact match
    ]
    anchor = resolve_anchor('"Hello,"', blocks)
    assert anchor is not None
    assert anchor.block_id == "i" * 12
    assert anchor.matched_text == '"Hello,"'


def test_second_block_exact_match():
    blocks = [
        _block("First block content.", block_id="f" * 12),
        _block("Second block has the target phrase.", block_id="g" * 12),
    ]
    anchor = resolve_anchor("target phrase", blocks)
    assert anchor is not None
    assert anchor.block_id == "g" * 12
    assert blocks[1]["text"][anchor.start:anchor.end] == "target phrase"


def test_offsets_slice_matched_text():
    # Property-style: across a spread of fixtures the raw slice invariant holds.
    fixtures = [
        ("The quick brown fox.", "quick brown"),
        ("She paused.  The  rain\nfell.", "The rain fell"),
        ("“Hello,” he said.", '"Hello,"'),
        ("Dash—here and there… done.", "Dash-here and there... done"),
        ("Café naïve résumé.", "naïve résumé"),
        ("A whole block, verbatim.", "A whole block, verbatim."),
        ("The rain\r\nfell  hard.", "rain fell hard"),  # Windows-authored text
    ]
    for raw, quote in fixtures:
        blocks = [_block(raw)]
        anchor = resolve_anchor(quote, blocks)
        assert anchor is not None, f"expected a match for {quote!r} in {raw!r}"
        assert isinstance(anchor, IssueAnchor)
        assert raw[anchor.start:anchor.end] == anchor.matched_text
