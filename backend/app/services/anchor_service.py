"""Anchor resolution for review issues (Phase 2, FDD attribution v1).

A review issue carries a verbatim ``quote`` lifted from the model's output.
To render it as an inline anchor the backend must locate that quote in the
reviewed version's blocks and report offsets into the block's RAW text, so
the frontend can re-verify with ``block.text[start:end] == matched_text``.

Two passes:

1. **Exact** — plain substring search of the quote in each block's text.
2. **Fuzzy** — normalize whitespace runs, smart quotes, en/em dashes and
   ellipsis on BOTH the quote and each block's text, search the normalized
   quote in the normalized text, then map the normalized match offsets back
   to RAW offsets via an index built during normalization.

Each pass anchors only when EXACTLY ONE block matches. A quote found verbatim
in two or more blocks is ambiguous — the issue carries no block id, so which
block the model meant is unknowable — and returns ``None`` rather than guessing
the first (a wrong guess can splice a fix into the wrong, possibly writer-owned,
passage). A quote repeated inside a single block still anchors that block's
first occurrence. Quotes that span more than one block are not anchored (v1
limitation). An empty/whitespace-only quote never anchors. A miss returns
``None`` — the caller buckets unmatched quotes as general notes rather than
dropping them.

Pure functions: no DB access, no I/O, no side effects.
"""
from __future__ import annotations

from typing import Optional

from app.models.review import IssueAnchor

# Character-level normalization map (single char -> single char). These keep
# the raw<->normalized index mapping 1:1, so offsets need no shifting.
_CHAR_MAP = {
    "‘": "'",   # ‘ left single quote
    "’": "'",   # ’ right single quote / apostrophe
    "“": '"',   # “ left double quote
    "”": '"',   # ” right double quote
    "–": "-",   # – en dash
    "—": "-",   # — em dash
}

# Ellipsis expands one raw char -> three normalized chars; handled explicitly
# so the index map stays correct.
_ELLIPSIS = "…"  # …


def _normalize(text: str) -> tuple[str, list[int]]:
    """Return ``(normalized_text, index_map)``.

    ``index_map[i]`` is the offset in the ORIGINAL ``text`` that produced
    ``normalized_text[i]``. Its length is ``len(normalized_text) + 1`` — the
    final entry maps the end-of-string position, so a normalized ``[start:end]``
    match maps cleanly to raw ``[index_map[start]:index_map[end]]``.

    Normalization rules (both sides use this identically):
      - collapse any run of whitespace to a single space
      - strip leading/trailing whitespace
      - smart quotes -> ascii quotes, en/em dash -> '-', ellipsis -> '...'
    """
    out_chars: list[str] = []
    index_map: list[int] = []

    pending_ws_start: Optional[int] = None  # raw offset where current ws run began

    def flush_space() -> None:
        """Emit a single collapsed space for a pending whitespace run."""
        nonlocal pending_ws_start
        if pending_ws_start is None:
            return
        # Leading whitespace runs are dropped here: when nothing has been
        # emitted yet (``out_chars`` empty) the run produces no space, which
        # is what implements "strip the left end". Interior runs collapse to
        # one space mapped to the run's first raw offset.
        if out_chars:  # not at the very start -> interior whitespace
            out_chars.append(" ")
            index_map.append(pending_ws_start)
        pending_ws_start = None

    for i, ch in enumerate(text):
        if ch.isspace():
            if pending_ws_start is None:
                pending_ws_start = i
            continue
        # A non-space char ends any pending whitespace run.
        flush_space()
        if ch == _ELLIPSIS:
            for _ in range(3):
                out_chars.append(".")
                index_map.append(i)
        else:
            mapped = _CHAR_MAP.get(ch, ch)
            out_chars.append(mapped)
            index_map.append(i)

    # Trailing whitespace run (pending_ws_start set) is intentionally dropped.
    # Append the end sentinel: maps the position just past the last emitted char.
    if index_map:
        # end offset = one past the raw offset of the last emitted normalized char
        last_raw = index_map[-1]
        # find raw length of that source char run: for ellipsis/mapped chars the
        # source is a single raw char, so end is last_raw + 1.
        index_map.append(last_raw + 1)
    else:
        index_map.append(0)

    return "".join(out_chars), index_map


def resolve_anchor(quote: Optional[str], blocks: list[dict]) -> Optional[IssueAnchor]:
    """Locate ``quote`` in ``blocks`` and return an :class:`IssueAnchor`.

    Block dict contract: each dict must carry ``"id"`` and ``"text"``.
    ``"id"`` is trusted — blocks come from our own storage, so a missing id
    is a programming error and a ``KeyError`` is acceptable. ``"text"`` is
    guarded (missing key or ``None`` is treated as empty) because legacy
    Mongo documents and LLM-adjacent plumbing produce dirty shapes, and one
    dirty block must not poison anchoring for the whole review.

    Returns ``None`` for ``None``/empty/whitespace-only quotes, cross-block
    quotes, quotes that match two or more blocks (ambiguous), and genuine
    misses. ``start``/``end`` index the block's RAW ``text`` and
    ``matched_text`` is exactly ``text[start:end]``.
    """
    if quote is None or not quote.strip():
        return None

    # --- Pass 1: exact substring. Anchor ONLY when exactly one block contains
    # the quote. A quote appearing verbatim in two or more blocks is ambiguous:
    # an issue carries only a quote, never a block id (the model never sees ids),
    # so we cannot know which block it meant. Silently taking the first — which
    # may be a writer-owned block earlier in the document — lets a
    # manually-accepted fix splice an ai_edit into the wrong passage and
    # re-attribute the writer's prose. Bucket ambiguity as a general note (None)
    # instead. A quote repeated inside a SINGLE block is NOT ambiguous about
    # which block it belongs to — anchor its first occurrence there. ---
    exact_hits = []
    for block in blocks:
        text = block.get("text") or ""
        idx = text.find(quote)
        if idx != -1:
            exact_hits.append((block, text, idx))
    if len(exact_hits) > 1:
        return None
    if len(exact_hits) == 1:
        block, text, idx = exact_hits[0]
        end = idx + len(quote)
        return IssueAnchor(
            block_id=block["id"],
            start=idx,
            end=end,
            matched_text=text[idx:end],
        )

    # --- Pass 2: normalized fuzzy, map normalized offsets back to raw. Same
    # single-match rule: a normalized quote matching two or more blocks is
    # ambiguous and returns None. ---
    norm_quote, _ = _normalize(quote)
    if not norm_quote:
        return None

    fuzzy_hits = []
    for block in blocks:
        text = block.get("text") or ""
        norm_text, index_map = _normalize(text)
        n_idx = norm_text.find(norm_quote)
        if n_idx != -1:
            fuzzy_hits.append((block, text, index_map, n_idx))
    if len(fuzzy_hits) != 1:
        return None  # zero matches (genuine miss) or ambiguous across blocks

    block, text, index_map, n_idx = fuzzy_hits[0]
    n_end = n_idx + len(norm_quote)
    # Ellipsis expands 1 raw char -> 3 normalized dots; if the quote
    # boundary lands mid-expansion, the raw slice still honors the
    # invariant text[start:end] == matched_text, but matched_text may
    # include or exclude the whole raw "…" rather than a fraction of it.
    raw_start = index_map[n_idx]
    raw_end = index_map[n_end]
    return IssueAnchor(
        block_id=block["id"],
        start=raw_start,
        end=raw_end,
        matched_text=text[raw_start:raw_end],
    )
