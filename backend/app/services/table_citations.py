"""Pure-function citation contract for Table Read chat surfaces.

Marker contract
----------------
Model output may embed inline citation markers of the form::

    [cite:<doc>:<id>]

where ``<doc>`` is one of the allowed document kinds:

    manuscript | outline | concept | letter | canon

and ``<id>`` is an opaque reference id (block id, fact id, etc.) whose
validity is determined entirely by the caller-supplied ``known_ids`` map
(``doc -> set of valid ref ids``). This module never touches the
database — the caller is responsible for resolving ``known_ids`` from
whatever store is authoritative for the project.

``validate_citations`` scans free text for these markers and returns a
``(display_text, citations)`` pair:

- Markers whose ``doc`` is an allowed doc kind AND whose ``id`` is present
  in ``known_ids[doc]`` are VALID: they are stripped from the display
  text and surfaced as a citation entry ``{"doc": doc, "ref_id": id}``.
  Duplicate valid markers (same doc + id) collapse to a single entry,
  preserving first-seen order.
- Any other marker — unknown doc, doc not present in ``known_ids``,
  id not in the known set, or a malformed/nested/unclosed marker — is
  treated as a hallucination. It is stripped from the display text but
  never surfaced as a citation. This mirrors the ask_canon honesty rule:
  an unvalidated citation is never shown to the user.

A **bare** ``[<24-hex>]`` token (a raw Mongo ObjectId in brackets, which a
model sometimes emits when it fumbles the ``[cite:canon:<id>]`` format) is
handled the same way: promoted to a citation if the id is known, otherwise
stripped — so a raw ObjectId never reaches the reader (GW3.6 slice 1a). Only
exactly-24-lowercase-hex bracketed tokens qualify; ordinary bracketed prose
(``[note]``, ``[1]``, short block ids) is left untouched.

This module performs no I/O and raises no exceptions for malformed
input; worst case, malformed markers are left in place or stripped
without producing a citation entry.
"""

from __future__ import annotations

import re

# THE registry of citable document kinds — the ONE source of truth. ALLOWED_DOCS
# derives from it, and the table pipeline builds its known-ids keys from it too,
# so the two lists can never drift. The frontend mirror is docLabels.ts, pinned
# by a parity test (test_table_citations::test_citable_docs_match_frontend).
CITABLE_DOCS = ("manuscript", "outline", "concept", "letter", "canon")

ALLOWED_DOCS = frozenset(CITABLE_DOCS)

# Matches a well-formed marker: [cite:<doc>:<id>] where doc/id contain no
# ']', ':' or '[' characters (so nested/malformed markers never match).
_MARKER_RE = re.compile(r"\[cite:([^\[\]:]+):([^\[\]:]+)\]")

# Catches any remaining bracketed "[cite:...]" debris (malformed, nested,
# empty-field, or otherwise) so it never leaks into display text.
_DEBRIS_RE = re.compile(r"\[cite:[^\[\]]*\]")

# Unclosed marker trailing off to end of string, e.g. "[cite:manuscript:id".
_UNCLOSED_RE = re.compile(r"\[cite:[^\[\]]*$")

# GW3.6 slice 1a: a bare 24-hex ObjectId in brackets — e.g.
# "[69c606f3f726387a8df063e8]" — is what a model emits when it fumbles the
# [cite:canon:<id>] marker format. The raw ObjectId must never reach the reader.
# Exactly 24 lowercase hex chars so ordinary bracketed prose ("[note]", "[1]"),
# short block ids, and wrong-length/uppercase tokens are left untouched.
_BARE_ID_RE = re.compile(r"\[([0-9a-f]{24})\]")

# When a bare id matches a known ref, which doc owns it? Canon fact ids are the
# realistic bare-ObjectId case, so canon is checked first; a 24-hex id practically
# never collides with the 12-char/uuid block ids of the other docs, but the order
# makes resolution deterministic if one ever did.
_BARE_ID_DOC_PRIORITY = ("canon", "manuscript", "concept", "outline", "letter")

_WHITESPACE_RE = re.compile(r"[ \t]{2,}")

# "…set people free [cite:canon:x]." would strip to "free ." — so take the spaces
# out around a marker that sits right before punctuation, while the marker still
# shows where it is. Never tidy punctuation anywhere else: ".38", ".env" and
# ". . ." are the writer's own. Hence the lookahead: a mark followed by a letter,
# digit or dot starts something rather than ending a sentence.
_MARKER_TOKEN = r"(?:\[cite:[^\[\]]*\]|\[[0-9a-f]{24}\])"
_MARKER_TOKEN_RE = re.compile(_MARKER_TOKEN)
_MARKERS_BEFORE_PUNCT_RE = re.compile(
    rf"[ \t]+{_MARKER_TOKEN}(?:[ \t]*{_MARKER_TOKEN})*[ \t]*(?=[,;:!?.](?![\w.]))")

# Bound on the nested-debris strip fixpoint — each iteration removes at least the
# innermost bracketed marker, so convergence is fast; the cap only guards against
# a pathological adversarial input spinning.
_STRIP_FIXPOINT_ITERS = 12


def validate_citations(
    text: str,
    project_id: str,  # noqa: ARG001 - accepted for signature symmetry/logging only
    known_ids: dict[str, set[str]],
) -> tuple[str, list[dict]]:
    """Strip citation markers from ``text`` and return validated citations.

    Args:
        text: Raw model output potentially containing ``[cite:doc:id]``
            markers.
        project_id: Project scope, accepted for signature symmetry and
            future logging. This function performs no DB lookups.
        known_ids: Map of doc kind -> set of valid ref ids for this
            project, supplied by the caller.

    Returns:
        A ``(display_text, citations)`` tuple. ``display_text`` has all
        recognized and malformed citation markers removed, with light
        whitespace tidy-up. ``citations`` is a de-duplicated,
        first-seen-order list of ``{"doc": str, "ref_id": str}`` entries
        for markers that passed validation.
    """
    if not text:
        return "", []

    seen: set[tuple[str, str]] = set()
    citations: list[dict] = []

    def _replace(match: re.Match) -> str:
        doc = match.group(1)
        ref_id = match.group(2)
        if doc in ALLOWED_DOCS and ref_id in known_ids.get(doc, set()):
            key = (doc, ref_id)
            if key not in seen:
                seen.add(key)
                citations.append({"doc": doc, "ref_id": ref_id})
        # Valid or not, the marker is always stripped from display text.
        return ""

    def _replace_bare(match: re.Match) -> str:
        """Handle a bare [<24-hex>] token: promote to a citation if the id is
        known (chip), else strip it. Either way the raw ObjectId never survives
        into display text."""
        ref_id = match.group(1)
        for doc in _BARE_ID_DOC_PRIORITY:
            if ref_id in known_ids.get(doc, set()):
                key = (doc, ref_id)
                if key not in seen:
                    seen.add(key)
                    citations.append({"doc": doc, "ref_id": ref_id})
                break
        return ""

    display = _MARKERS_BEFORE_PUNCT_RE.sub(
        lambda m: "".join(_MARKER_TOKEN_RE.findall(m.group(0))), text)
    display = _MARKER_RE.sub(_replace, display)
    display = _BARE_ID_RE.sub(_replace_bare, display)
    # Strip any leftover malformed/nested marker debris that the well-formed
    # pattern didn't match (e.g. "[cite:manuscript:]", "[cite::id]",
    # "[cite:[cite:x]]"). Adversarial NESTING needs a FIXPOINT: stripping the
    # innermost "[cite:...]" can expose a fresh outer one a single pass would
    # leave behind (doubly-nested markers). Re-run the well-formed collector +
    # both debris patterns until the string stabilises, bounded so a pathological
    # input can never spin. Any newly-exposed well-formed marker still validates
    # through _replace (so a valid id nested one level deep is still honoured).
    for _ in range(_STRIP_FIXPOINT_ITERS):
        stripped = _MARKER_RE.sub(_replace, display)
        stripped = _BARE_ID_RE.sub(_replace_bare, stripped)
        stripped = _DEBRIS_RE.sub("", stripped)
        stripped = _UNCLOSED_RE.sub("", stripped)
        if stripped == display:
            break
        display = stripped

    # Light whitespace tidy-up: collapse runs of 2+ spaces/tabs left by a
    # mid-sentence strip. Leave newlines and single spaces untouched.
    display = _WHITESPACE_RE.sub(" ", display).strip()

    return display, citations


def has_citation_markers(text: str) -> bool:
    """True if ``text`` contains anything :func:`validate_citations` would strip —
    a ``[cite:...]`` marker OR a bare ``[<24-hex>]`` ObjectId (the GW3.6 leak).

    Lets a caller keep a byte-identical fast path for genuinely marker-free prose
    (skip the strip + whitespace tidy-up) while still catching a bare ObjectId a
    model emitted instead of a proper marker.
    """
    if not text:
        return False
    return "[cite:" in text or _BARE_ID_RE.search(text) is not None
