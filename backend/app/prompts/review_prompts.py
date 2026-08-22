"""Editorial review prompt builders (Phase 2, docs/fdd.md §2.3).

The house editor is one consistent voice (genre personas were dropped, FDD
§8 decision 3): confident, concrete, and on the writer's side — it names what
works before what doesn't, and every criticism points at a specific sentence
and a specific move to make it better.

Each builder returns ``(system, messages)`` where ``messages`` is a list of
``{"role", "content"}`` dicts (a single user turn today). The pipeline feeds
``messages[-1]["content"]`` to the provider as the prompt and ``system`` as the
system prompt; on a parse-retry it appends a correction turn.

The model never sees block ids. The manuscript is rendered as paragraph-
numbered plain prose (``¶1``, ``¶2`` …) so the editor can point at paragraphs
in prose while the backend re-anchors verbatim quotes to blocks itself.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

Messages = List[dict]

# --- shared rendering helpers ------------------------------------------------


def render_manuscript(blocks: List[dict]) -> str:
    """Paragraph-numbered plain prose. Block ids are never emitted.

    ``blocks`` are plain dicts (``{"text": ..., "type"?: ..., "level"?: ...}``).
    Empty blocks are skipped so numbering tracks visible prose.
    """
    lines: List[str] = []
    n = 0
    for block in blocks:
        text = (block.get("text") or "").strip()
        if not text:
            continue
        n += 1
        lines.append(f"¶{n}  {text}")
    return "\n\n".join(lines)


def _render_rules(rules: Optional[List[dict]]) -> str:
    if not rules:
        return "(no house rules on file for this work yet)"
    out: List[str] = []
    for r in rules:
        rid = r.get("id") or r.get("_id") or "?"
        dim = r.get("dimension", "")
        text = r.get("rule") or r.get("rule_text") or ""
        rtype = r.get("rule_type", "")
        tag = f"{dim}/{rtype}".strip("/")
        out.append(f"- [{rid}] ({tag}) {text}")
    return "\n".join(out)


def _render_examples(examples: Optional[List[dict]]) -> str:
    if not examples:
        return "(no calibration passages on file)"
    out: List[str] = []
    for e in examples:
        dim = e.get("dimension", "")
        score = e.get("score", "?")
        passage = (e.get("passage") or "").strip()
        annotation = (e.get("annotation") or "").strip()
        out.append(f"- [{dim} · {score}/10] {passage}\n  why: {annotation}")
    return "\n".join(out)


# --- voice anchors (Phase 5, §2.3/§3) ----------------------------------------
#
# Approved voice anchors inject into BOTH review passes and are DISCLOSED there.
# The section helpers below return "" when no anchors are present, so a review
# with zero approved anchors builds a byte-identical prompt to Phase 2 (pinned
# by test_letter_prompt_without_anchors_unchanged / the no-anchors pipeline
# test) — no anchors means no contrast basis, so no drift dimension is invented.


def _render_anchor_exemplars(anchors: List[dict]) -> str:
    """Render approved anchors as an id-prefixed exemplar list so the model can
    cite ``contrast_anchor_id`` (validated server-side). One shared format."""
    out: List[str] = []
    for a in anchors:
        aid = a.get("id") or a.get("_id") or "?"
        digest = (a.get("digest") or "").strip()
        text = (a.get("text") or "").strip()
        head = f"- [{aid}]"
        if digest:
            head += f" ({digest})"
        out.append(f"{head} {text}")
    return "\n".join(out)


def _letter_anchor_section(anchors: Optional[List[dict]]) -> str:
    """Voice exemplars for the letter pass (scoring context only — the drift
    *dimension* rides the comments pass). ``""`` when no anchors → unchanged."""
    if not anchors:
        return ""
    return (
        "\n\nThe writer's voice — anchor exemplars (passages that sound like the "
        "writer; weigh the voice score against these):\n"
        f"{_render_anchor_exemplars(anchors)}"
    )


def _comments_anchor_section(anchors: Optional[List[dict]]) -> str:
    """Voice exemplars + the voice-drift instruction for the comments pass.
    ``""`` when no anchors → the prompt (and the system contract) is unchanged,
    and no drift comment can be produced."""
    if not anchors:
        return ""
    return (
        "\n\nThe writer's voice — anchor exemplars (passages that sound like the "
        "writer). Each is prefixed with its id:\n"
        f"{_render_anchor_exemplars(anchors)}\n\n"
        'When a stretch of the manuscript reads AI-generic or off-voice against '
        'these exemplars, add a margin comment with "dimension": "voice_drift", '
        'the offending words as "quote" (verbatim, as always), "contrast" set to '
        'the text of the single nearest anchor exemplar (the "this sounds like '
        'you" side of the pairing), and "contrast_anchor_id" set to that '
        "exemplar's id. Cite ONLY an id from the list above — never invent one; "
        "a drift comment whose id is not listed is dropped."
    )


# --- letter ------------------------------------------------------------------

_LETTER_SYSTEM = """\
You are the house editor at a literary press, writing the editorial letter that \
accompanies a manuscript back to its author. You have read closely and you \
respect the writer: you name what is working before what is not, you are \
concrete rather than vague, and you never flatter or condescend. Your judgments \
are calibrated to the house rules and calibration passages you are given — cite \
the rule ids that actually informed a score.

Structure the letter (markdown) in three movements:
1. The overall read — what this draft is doing and what is genuinely working.
2. The scorecard, dimension by dimension: for each, the score, the one sentence \
from the manuscript that anchors that band, and the concrete move that would \
lift it one point ("to move this from 6 to 7: …").
3. A short prioritized plan grouped as Must / Should / Could.

Write to the writer, in the second person, warm but exacting. Never reference \
paragraph numbers ("¶3", "paragraph 3") inside the letter — the writer does not \
see those markers; quote their actual words instead.

Return STRICT JSON and nothing else — no prose around it, no markdown fences:
{"letter_md": "<the full letter as markdown>",
 "scorecard": [
   {"dimension": "<dimension>", "score": <integer 1-10>,
    "anchor_sentence": "<one sentence quoted from the manuscript>",
    "move_up": "<the concrete move to gain one point>",
    "rule_ids": ["<ids of house rules that informed this score>"]}
 ]}
Every score is an integer from 1 to 10. Keep the scorecard to the dimensions \
you were given rules/passages for — or, when the request names default \
dimensions instead, exactly those. Do not invent dimensions, and score each \
dimension at most once."""

# Scored when no house rules/calibration passages exist yet to derive
# dimensions from — a sensible fixed craft baseline.
DEFAULT_DIMENSIONS = ("voice", "pacing", "character", "clarity", "stakes")


def build_letter_prompt(
    manuscript_text: str,
    rules: Optional[List[dict]],
    examples: Optional[List[dict]],
    persona: str = "house-editor",
    anchors: Optional[List[dict]] = None,
) -> Tuple[str, Messages]:
    user = f"""\
Here is the manuscript, paragraph-numbered for reference. Paragraph numbers are \
for your orientation only — quote the writer's actual words in your letter.

--- MANUSCRIPT ---
{manuscript_text}
--- END MANUSCRIPT ---

House rules in force (cite these ids in rule_ids where they informed a score):
{_render_rules(rules)}

Calibration passages (the house's taste, for scoring reference):
{_render_examples(examples)}{_letter_anchor_section(anchors)}
{_dimension_instruction(rules, examples)}
Write the editorial letter and scorecard now. Return STRICT JSON per the \
contract."""
    return _LETTER_SYSTEM, [{"role": "user", "content": user}]


def _dimension_instruction(rules: Optional[List[dict]], examples: Optional[List[dict]]) -> str:
    """When there are no rules or passages to derive dimensions from, name the
    default dimension list explicitly so the scorecard is never model-invented."""
    if rules or examples:
        return ""
    return (
        "\nNo house rules or calibration passages exist yet, so score exactly "
        f"these default dimensions: {', '.join(DEFAULT_DIMENSIONS)}.\n"
    )


# --- comments ----------------------------------------------------------------

_COMMENTS_SYSTEM = """\
You are the house editor doing a line pass: marking specific moments in the \
manuscript with margin comments. Each comment fixes on an exact stretch of the \
writer's prose and says, briefly, what to do about it. You mark strengths as \
well as problems — a great sentence deserves a note too.

Severity ladder:
- "must"     — a real problem the writer should not ship past.
- "should"   — a clear improvement worth making.
- "could"    — an optional lift, taste-level.
- "strength" — something working that the writer should protect.

Return STRICT JSON and nothing else — no prose around it, no markdown fences:
{"issues": [
  {"severity": "must|should|could|strength",
   "dimension": "<dimension>",
   "summary": "<one line: what and why>",
   "quote": "<the exact words from the manuscript this note is about>",
   "proposed_fix": "<concrete suggested revision, or empty for a strength>",
   "rule_ids": ["<ids of house rules behind this note>"]}
]}

The "quote" is load-bearing and must be copied VERBATIM from the manuscript — \
character for character, including punctuation and casing. Do NOT quote the \
"¶N" markers. Keep each quote to a single paragraph and at most 40 words. Never \
use an ellipsis or any truncation marker inside a quote; if a passage is too \
long, quote a shorter exact substring instead. A quote that is not an exact \
substring of the manuscript is useless and will be dropped."""


def build_comments_prompt(
    manuscript_text: str,
    rules: Optional[List[dict]],
    examples: Optional[List[dict]],
    anchors: Optional[List[dict]] = None,
) -> Tuple[str, Messages]:
    user = f"""\
Here is the manuscript, paragraph-numbered for reference. Quote the writer's \
actual words — never the "¶N" markers.

--- MANUSCRIPT ---
{manuscript_text}
--- END MANUSCRIPT ---

House rules in force (cite these ids in rule_ids where relevant):
{_render_rules(rules)}

Calibration passages (the house's taste):
{_render_examples(examples)}{_comments_anchor_section(anchors)}

Mark your margin comments now. Return STRICT JSON per the contract, with every \
quote copied verbatim from the manuscript."""
    return _COMMENTS_SYSTEM, [{"role": "user", "content": user}]


# --- fix ---------------------------------------------------------------------

_FIX_BEGIN = "⟦BEGIN-SELECTION⟧"
_FIX_END = "⟦END-SELECTION⟧"

_FIX_SYSTEM = f"""\
You are the house editor making a single, surgical line edit. You are shown one \
paragraph of the manuscript with a selection marked by {_FIX_BEGIN} … {_FIX_END}. \
You will rewrite ONLY the selected span to address the note; the text outside \
the markers is fixed context you must not change.

Rules:
- Return the replacement for the SELECTION ONLY — not the whole paragraph.
- Your replacement is spliced in exactly where the selection was, so it must \
read grammatically against the words immediately before and after it.
- Never produce a pure insertion. If the note wants new material, express it by \
replacing an adjacent span with a longer one that contains the addition — the \
selection you were given is already chosen so this works.
- An empty replacement is allowed and means "delete the selection".
- Do NOT include any newline characters in the replacement — it stays within \
the paragraph.

Return STRICT JSON and nothing else — no prose, no markdown fences:
{{"new_text": "<the replacement for the selected span>"}}"""


# --- fix (continued) ---------------------------------------------------------
# (build_discuss_prompt + _DISCUSS_SYSTEM removed in GW3 Phase 2 — the per-issue
# discuss endpoint is retired; discussion moved to the table.turn pipeline.)


def build_fix_prompt(
    block_text: str,
    span_start: int,
    span_end: int,
    issue_summary: str,
    proposed_fix: Optional[str],
) -> Tuple[str, Messages]:
    marked = (
        block_text[:span_start]
        + _FIX_BEGIN
        + block_text[span_start:span_end]
        + _FIX_END
        + block_text[span_end:]
    )
    selection = block_text[span_start:span_end]
    user = f"""\
Paragraph (the selection to rewrite is between the markers):

{marked}

The editor's note on the selection:
- what: {issue_summary}
- suggested direction: {proposed_fix or "(none given — use your judgment)"}

The exact selected text you are replacing is:
{selection!r}

Return STRICT JSON with the replacement for the selection only."""
    return _FIX_SYSTEM, [{"role": "user", "content": user}]
