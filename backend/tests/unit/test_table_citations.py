"""Unit tests for the pure-function citation contract module.

Covers the [cite:<doc>:<id>] marker contract: valid markers are stripped
and returned as citation entries; hallucinated/unknown markers are
stripped and silently dropped (never surfaced). Malformed/nested markers
must never crash.
"""

import re
from pathlib import Path

from app.services.table_citations import CITABLE_DOCS, validate_citations


def test_valid_manuscript_marker_is_stripped_and_returned():
    text = "The door creaked open [cite:manuscript:blk-1] and she stepped in."
    known_ids = {"manuscript": {"blk-1", "blk-2"}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert "[cite:" not in display
    assert "blk-1" not in display
    assert citations == [{"doc": "manuscript", "ref_id": "blk-1"}]


def test_multiple_docs_validated_in_first_seen_order():
    text = (
        "Per the manuscript [cite:manuscript:blk-1], the canon fact "
        "[cite:canon:f_abc] confirms this, as does the letter [cite:letter:ltr-9]."
    )
    known_ids = {
        "manuscript": {"blk-1"},
        "canon": {"f_abc"},
        "letter": {"ltr-9"},
    }

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert "[cite:" not in display
    assert citations == [
        {"doc": "manuscript", "ref_id": "blk-1"},
        {"doc": "canon", "ref_id": "f_abc"},
        {"doc": "letter", "ref_id": "ltr-9"},
    ]


def test_hallucinated_id_is_stripped_and_not_returned():
    text = "This is made up [cite:manuscript:blk-999] entirely."
    known_ids = {"manuscript": {"blk-1"}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert "[cite:" not in display
    assert "blk-999" not in display
    assert citations == []


def test_unknown_doc_token_is_stripped_and_not_returned():
    text = "Bogus source here [cite:bogusdoc:id-1] in the middle."
    known_ids = {"manuscript": {"id-1"}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert "[cite:" not in display
    assert citations == []


def test_dedup_same_citation_twice_yields_one_entry():
    text = "First mention [cite:manuscript:blk-1] and again [cite:manuscript:blk-1] here."
    known_ids = {"manuscript": {"blk-1"}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert "[cite:" not in display
    assert citations == [{"doc": "manuscript", "ref_id": "blk-1"}]


def test_malformed_nested_and_unclosed_markers_do_not_crash():
    known_ids = {"manuscript": {"blk-1"}, "canon": {"f_abc"}}

    cases = [
        "Nested weirdness [cite:[cite:x]] here.",
        "Empty id [cite:manuscript:] here.",
        "Empty doc [cite::id] here.",
        "Bogus doc [cite:bogusdoc:id] here.",
        "Unclosed marker [cite:manuscript:id trailing text",
    ]

    for text in cases:
        display, citations = validate_citations(text, "proj-1", known_ids)
        assert isinstance(display, str)
        assert isinstance(citations, list)
        # None of these contain a valid, known citation.
        assert citations == []


def test_nested_and_doubly_nested_debris_stripped_to_fixpoint():
    """Adversarial nesting must leave NO ``[cite`` residue in the display text —
    a single strip pass leaves an outer fragment on doubly-nested markers, so the
    strip runs to a fixpoint. The nested ids are NOT in known_ids, so nothing
    validates (the point is debris removal, not citation)."""
    known_ids = {"manuscript": {"blk-1"}}

    cases = [
        "Nested [cite:[cite:manuscript:x]] tail.",
        "Doubly [cite:[cite:[cite:manuscript:x]]] tail.",
        "Triple [cite:[cite:[cite:[cite:manuscript:x]]]] tail.",
        "Mixed [cite:[cite:manuscript:]] and [cite::[cite:bogus:y]] end.",
    ]

    for text in cases:
        display, citations = validate_citations(text, "proj-1", known_ids)
        assert "[cite" not in display, f"residue left in: {display!r}"
        assert "]]" not in display
        assert citations == []


def test_citable_docs_match_frontend_doclabels():
    """The backend citable-doc registry (CITABLE_DOCS) and the frontend galley
    doc keys (docLabels.ts DOC_LABELS) are ONE list expressed twice — this pins
    them so they can't drift. Reads the .ts source and greps its DOC_LABELS keys."""
    repo_root = Path(__file__).resolve().parents[3]
    doc_labels = repo_root / "frontend" / "src" / "workspace" / "galley" / "docLabels.ts"
    text = doc_labels.read_text(encoding="utf-8")

    # Isolate the DOC_LABELS object literal, then grep its keys.
    m = re.search(r"DOC_LABELS[^=]*=\s*\{(.*?)\};", text, re.DOTALL)
    assert m, "could not locate DOC_LABELS object literal in docLabels.ts"
    frontend_keys = set(re.findall(r"(\w+)\s*:", m.group(1)))

    assert frontend_keys == set(CITABLE_DOCS), (
        f"frontend DOC_LABELS keys {frontend_keys} != CITABLE_DOCS {set(CITABLE_DOCS)}"
    )


def test_outline_is_a_citable_doc():
    """GW3.5: outline entries (beats) are citable — [cite:outline:<id>] validates
    and surfaces when the beat id is known; 'outline' is in the registry."""
    assert "outline" in CITABLE_DOCS
    display, citations = validate_citations(
        "See the beat [cite:outline:beat-1] here.", "proj-1",
        {"outline": {"beat-1"}})
    assert citations == [{"doc": "outline", "ref_id": "beat-1"}]
    assert "[cite" not in display


def test_empty_text_and_empty_known_ids_returns_clean():
    display, citations = validate_citations("", "proj-1", {})
    assert (display, citations) == ("", [])

    display2, citations2 = validate_citations("no markers at all", "proj-1", {})
    assert display2 == "no markers at all"
    assert citations2 == []


def test_text_with_no_markers_is_unchanged():
    text = "Just a plain sentence with no citations whatsoever."
    known_ids = {"manuscript": {"blk-1"}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert display == text
    assert citations == []


# --- GW3.6 slice 1a: bare-ObjectId leak (a model emits [<24-hex>] instead of a
# proper [cite:canon:<id>] marker; the raw ObjectId must never reach the reader) ---

def test_bare_objectid_matching_known_canon_is_promoted():
    """A bare [<24-hex>] whose id is a known canon fact is promoted to a real
    canon citation (chip), not shown as a raw ObjectId."""
    fid = "69c606f3f726387a8df063e8"
    text = f"House rule applies here [{fid}] to this line."
    known_ids = {"canon": {fid}, "manuscript": {"blk-1"}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert fid not in display, f"raw ObjectId leaked: {display!r}"
    assert "[" not in display and "]" not in display
    assert citations == [{"doc": "canon", "ref_id": fid}]


def test_bare_objectid_unknown_is_stripped_not_surfaced():
    """A bare [<24-hex>] that matches no known id (e.g. a parroted calibration
    RULE id, which is never in known_ids) is stripped and never surfaced."""
    rid = "69c5f9924df9cea26e7b60d7"
    text = f"The editor cited [{rid}] mid-sentence."
    known_ids = {"canon": {"69c606f3f726387a8df063e8"}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert rid not in display
    assert "[" not in display and "]" not in display
    assert citations == []


def test_bare_objectid_dedups_with_proper_marker():
    """The same id via a proper [cite:canon:<id>] and a bare [<id>] collapses to
    one citation entry."""
    fid = "69c606f3f726387a8df063e8"
    text = f"First [cite:canon:{fid}] then again bare [{fid}] here."
    known_ids = {"canon": {fid}}

    display, citations = validate_citations(text, "proj-1", known_ids)

    assert fid not in display
    assert citations == [{"doc": "canon", "ref_id": fid}]


def test_non_objectid_brackets_are_left_untouched():
    """Only exactly-24-lowercase-hex bracketed tokens are treated as bare ids.
    Ordinary bracketed prose, short ids, wrong length, or non-hex must survive."""
    known_ids = {"canon": {"69c606f3f726387a8df063e8"}}
    survivors = [
        "A footnote [1] and an aside [note] remain.",
        "A short id [blk-1] stays.",
        "Twenty-three hex [69c606f3f726387a8df063e] is not an id.",
        "Twenty-five hex [69c606f3f726387a8df063e8a] is not an id.",
        "Uppercase [69C606F3F726387A8DF063E8] is not matched.",
    ]
    for text in survivors:
        display, citations = validate_citations(text, "proj-1", known_ids)
        assert citations == []
        # the bracketed token is preserved verbatim
        bracket = text[text.index("["):text.index("]") + 1]
        assert bracket in display, f"stripped a non-id bracket from {text!r} -> {display!r}"


def test_strip_closes_the_gap_before_punctuation():
    text = "It set people free [cite:canon:f1]. Did it [cite:canon:f1]? Wait [cite:canon:f1] ..."
    display, _ = validate_citations(text, "proj-1", {"canon": {"f1"}})
    assert display == "It set people free. Did it? Wait ..."


def test_prose_without_markers_keeps_its_own_spacing():
    text = "Vraiment ? Oui !"
    assert validate_citations(text, "proj-1", {})[0] == text


def test_gap_closing_leaves_the_rest_of_the_reply_alone():
    text = ("She keeps a .38 by the .env file. Wait . . . no [cite:canon:f1]. "
            "Chambered in [cite:canon:f1] .38 short.")
    display, _ = validate_citations(text, "proj-1", {"canon": {"f1"}})
    assert display == ("She keeps a .38 by the .env file. Wait . . . no. "
                       "Chambered in .38 short.")


def test_gap_closes_around_a_run_of_markers():
    text = "It set people free [cite:canon:f1] [cite:canon:f2] ."
    display, citations = validate_citations(text, "proj-1", {"canon": {"f1", "f2"}})
    assert display == "It set people free."
    assert [c["ref_id"] for c in citations] == ["f1", "f2"]
