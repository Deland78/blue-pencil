"""Prompt templates for all Ghost-Writer AI workflows.

Each function returns a fully rendered string ready to send to the LLM.
Prompt content is faithfully extracted from workflows.yaml, orchestrator.py,
book_editor.py, and story_writer.py.
"""

from __future__ import annotations

# ── Canon extraction prompt ───────────────────────────────────────


def canon_extraction_prompt(source_text: str, source_ref: str,
                            existing_entities: list[str]) -> str:
    """Extract PROPOSED canon facts from an approved artifact. Every fact must
    carry a verbatim quote; quotes are validated against source_text server-side
    (non-matching quotes flag the fact, mirroring the review anchoring rule)."""
    entities = ", ".join(existing_entities) or "(none yet)"
    return f"""\
Extract durable story facts from the text below. A fact is durable if a later
scene could contradict it (traits, world rules, timeline events, object states,
relationships). Skip one-off descriptions and mood.

Known entities (reuse these exact names; do not invent variants): {entities}

Return JSON only:
{{"facts": [{{
  "entity_type": "character|location|object|world_rule|timeline_event|relationship|plot_thread|style_guardrail|other",
  "entity_name": "Mina Park",
  "text": "One prose sentence stating the fact.",
  "importance": "critical|normal|minor",
  "effective_from": null,
  "quote": "verbatim supporting excerpt from the source, <=400 chars"
}}]}}

SOURCE ({source_ref}):
{source_text}"""


# ── Ask-the-canon prompt ──────────────────────────────────────────


def ask_canon_prompt(question: str, fact_lines: str) -> str:
    """Answer a question using ONLY the retrieved canon facts, with inline
    ``[fact:...]`` citations. Citations are validated SERVER-SIDE against the
    approved facts actually retrieved — the model is never trusted to cite
    honestly (canon_service.ask_canon strips hallucinated ids)."""
    return f"""\
Answer the question using ONLY the canon facts below. Cite fact ids inline
like [fact:abc123] after each claim. If the facts cannot answer it, say so —
do not guess, do not use outside knowledge.

FACTS:
{fact_lines}

QUESTION: {question}

Return JSON only: {{"answer": "...", "cited_fact_ids": ["..."], "in_canon": true|false}}"""


# ── Continuity verify + repair prompts (Task 8, §5c/§5d) ──────────


def continuity_verify_prompt(draft_text: str, canon_block: str) -> str:
    return f"""\
You are a continuity checker. Compare the DRAFT against CANON. Report only
actual contradictions — a fact being absent is not a violation.

CANON:
{canon_block}

DRAFT:
{draft_text}

Return JSON only:
{{"flags": [{{
  "fact_id": "the [fact:...] id contradicted",
  "draft_quote": "verbatim from DRAFT, <=200 chars",
  "explanation": "why this contradicts the fact",
  "severity": "clear|ambiguous"
}}]}}
"clear" = objectively contradicts (a number, a name, an established rule).
"ambiguous" = might be intentional story development. Never mark ambiguous as clear."""


def continuity_repair_prompt(flagged_sentence_span: str, fact_text: str,
                             draft_quote: str) -> str:
    return f"""\
Rewrite ONLY the span below so it no longer contradicts the canon fact.
Change as little as possible: keep voice, rhythm, and every detail that does
not conflict. Do not add new information.

CANON FACT: {fact_text}
CONTRADICTION: "{draft_quote}"
SPAN TO REWRITE:
{flagged_sentence_span}

Return only the rewritten span, no commentary."""


# ── Contract generation prompt ───────────────────────────────────


def contract_generation_prompt(
    outline_content: str,
    chapter_number: int,
    continuity_brief: str = "",
) -> str:
    """Prompt for generating a ChapterContract from an approved outline.

    Asks the LLM to extract contract elements (emotional beats, plot threads,
    foreshadowing seeds, narrative function) and return JSON matching the
    ChapterContract schema.
    """
    continuity_section = ""
    if continuity_brief:
        continuity_section = f"""
=== CONTINUITY CONTEXT ===
The following entities and foreshadowing elements exist in the story so far.
Use them to ensure the contract is consistent with what has already been established:
{continuity_brief}
"""

    return f"""\
Analyze the following chapter outline and generate a Chapter Contract — a set of
specific success criteria the chapter must satisfy.

=== CHAPTER OUTLINE (Chapter {chapter_number}) ===
{outline_content}
{continuity_section}
=== INSTRUCTIONS ===

Extract the following from the outline:

1. EMOTIONAL BEATS (2-4 beats)
   - What emotional moments must land in this chapter?
   - For each beat: who feels it, what they feel, and at what intensity.
   - Intensity levels: "low" (subtle undercurrent), "medium" (clear shift),
     "high" (pivotal emotional moment).

2. PLOT THREADS (all threads touched by this chapter)
   - Which plot threads does this chapter affect?
   - For each: what happens to it and what its status is.
   - Status values: "introduce" (new thread), "advance" (move forward),
     "complicate" (add obstacles), "resolve" (close out).

3. FORESHADOWING SEEDS (1-3 seeds)
   - What elements should be planted now for later payoff?
   - For each: the element to plant, a hint about its eventual payoff,
     and the subtlety level.
   - Subtlety levels: "overt" (reader notices), "embedded" (reader may notice),
     "thematic" (operates at theme level).

4. NARRATIVE FUNCTION (exactly 1)
   - What role does this chapter serve in the overall arc?
   - Role values: "setup", "rising_action", "midpoint", "escalation",
     "crisis", "climax", "falling_action", "resolution".
   - arc_position: Where in the story arc this chapter sits (e.g., "Act 1 — establishing the world").
   - chapter_promise: A SPECIFIC (not generic) one-sentence promise of what the
     reader will experience. Bad: "This chapter advances the plot." Good: "Elena
     discovers her mentor's betrayal, forcing her to choose between loyalty and truth."

Return ONLY this JSON (no other text):
{{
  "chapter_number": {chapter_number},
  "emotional_beats": [
    {{"description": "string", "character": "string or null", "intensity": "low|medium|high"}}
  ],
  "plot_threads": [
    {{"thread_name": "string", "advancement": "string", "status": "advance|complicate|resolve|introduce"}}
  ],
  "foreshadowing_seeds": [
    {{"element": "string", "payoff_hint": "string", "subtlety": "overt|embedded|thematic"}}
  ],
  "narrative_function": {{
    "role": "setup|rising_action|midpoint|escalation|crisis|climax|falling_action|resolution",
    "arc_position": "string",
    "chapter_promise": "string"
  }}
}}"""
