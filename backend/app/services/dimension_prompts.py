"""Dimension-specific evaluator prompt configs and builders.

Each of the five evaluation dimensions has its own prompt configuration
with scoring criteria, focus areas, and score anchors that calibrate
the LLM evaluator to produce consistent, well-grounded assessments.
"""
from __future__ import annotations

DIMENSION_CONFIG: dict[str, dict[str, str]] = {
    "structure_tension": {
        "name": "Structure & Tension",
        "criteria_summary": (
            "scene arc, pacing, stakes, cause-and-effect, micro-tension"
        ),
        "focus": (
            "Evaluate the narrative structure and tension management of this passage.\n"
            "Consider:\n"
            "- Scene-level arc: does the passage open with a hook, build tension, "
            "and close with momentum or a turning point?\n"
            "- Pacing: are beats spaced effectively? Is there dead air or rushed "
            "escalation?\n"
            "- Stakes clarity: does the reader understand what is at risk and why "
            "it matters?\n"
            "- Cause-and-effect logic: do events follow from prior actions rather "
            "than appearing arbitrarily?\n"
            "- Micro-tension: are there sentence-level questions that pull the "
            "reader forward?"
        ),
        "score_anchors": (
            "3-4: Flat pacing, no discernible arc, stakes unclear or absent.\n"
            "5-6: Adequate structure with a recognizable beginning-middle-end, "
            "but tension sags in the middle or stakes feel generic.\n"
            "7-8: Strong scene arc with purposeful pacing; stakes are personal "
            "and escalate; cause-and-effect is tight.\n"
            "9-10: Masterful control of tension with surprising yet inevitable "
            "turns; every beat earns its place; the reader cannot stop."
        ),
    },
    "character_agency": {
        "name": "Character Agency",
        "criteria_summary": (
            "decision-making, motivation, distinct voice in action, "
            "consequences, growth"
        ),
        "focus": (
            "Evaluate how effectively characters drive the narrative through "
            "their own choices and actions.\n"
            "Consider:\n"
            "- Decision-making: do characters make meaningful choices that shape "
            "the plot, rather than being buffeted by events?\n"
            "- Internal motivation: are the reasons behind actions clear and "
            "psychologically grounded?\n"
            "- Distinct voice in action: does each character's behavior reflect "
            "their unique personality and worldview?\n"
            "- Consequences: do character choices produce visible consequences "
            "that ripple forward?\n"
            "- Growth signal: does the passage hint at or show character "
            "development through action?\n"
            "- Introduction craft: is the character revealed through specific "
            "action and implication, or introduced through generic description "
            "and backstory exposition?"
        ),
        "score_anchors": (
            "3-4: Characters are passive recipients of plot; motivations are "
            "unclear or generic; actions feel interchangeable between characters.\n"
            "5-6: Characters make choices but motivations are surface-level; "
            "some actions could belong to any character; consequences are muted.\n"
            "7-8: Characters drive the plot through distinct, motivated choices; "
            "consequences are visible; voices are distinguishable in action.\n"
            "9-10: Every action reveals character; choices are surprising yet "
            "inevitable given who the character is; consequences reshape the world."
        ),
    },
    "voice_originality": {
        "name": "Voice & Originality",
        "criteria_summary": (
            "narrative voice distinctiveness, imagery freshness, perspective, "
            "surprise, consistency"
        ),
        "focus": (
            "Evaluate the distinctiveness and freshness of the narrative voice "
            "and creative choices.\n"
            "Consider:\n"
            "- Narrative voice: is the prose style distinctive, or does it read "
            "like generic fiction?\n"
            "- Imagery and metaphor: are figurative devices fresh, or do they "
            "rely on cliches?\n"
            "- Perspective: does the point of view offer a unique lens on the "
            "story events?\n"
            "- Surprise: are there moments of unexpected language, framing, or "
            "insight that reward the reader?\n"
            "- Consistency: does the voice remain coherent throughout rather than "
            "shifting register randomly?"
        ),
        "score_anchors": (
            "3-4: Generic prose with stock phrases and cliched imagery; the voice "
            "is indistinguishable from AI-generated boilerplate.\n"
            "5-6: Competent prose with occasional flashes of personality; some "
            "fresh images mixed with familiar ones; voice is present but mild.\n"
            "7-8: Distinctive voice that rewards rereading; imagery is largely "
            "fresh; the perspective adds something only this narrator could offer.\n"
            "9-10: Unmistakable voice that could be identified in a blind test; "
            "language choices are inventive yet precise; the reader sees the world "
            "differently after reading."
        ),
    },
    "craft": {
        "name": "Craft",
        "criteria_summary": (
            "sentence variety, word choice, show vs. tell, dialogue quality, "
            "economy, subtext"
        ),
        "focus": (
            "Evaluate the technical prose craft at the sentence and paragraph "
            "level.\n"
            "Consider:\n"
            "- Sentence variety: is there a mix of lengths and structures, or "
            "does the prose fall into monotonous patterns?\n"
            "- Word choice: are words precise, concrete, and evocative rather "
            "than vague or overblown?\n"
            "- Show vs. tell: does the passage convey emotion and information "
            "through concrete detail and action rather than abstract statement?\n"
            "- Dialogue quality: is dialogue natural, subtext-laden, and "
            "distinct per character (if dialogue is present)?\n"
            "- Economy: is every sentence earning its place, or is there "
            "padding and redundancy?\n"
            "- Subtext and strategic withholding: does the passage create "
            "meaningful gaps for reader participation (iceberg effect), or is "
            "everything stated explicitly with no layers beneath the surface?"
        ),
        "score_anchors": (
            "3-4: Monotonous sentence patterns; vague or purple word choices; "
            "heavy telling with little showing; dialogue is stilted or expository.\n"
            "5-6: Competent prose with some variety; word choice is adequate but "
            "rarely surprising; a mix of showing and telling; dialogue functions "
            "but lacks subtext.\n"
            "7-8: Confident prose with purposeful rhythm; precise word choices; "
            "strong showing with telling used deliberately; dialogue carries "
            "subtext and character.\n"
            "9-10: Every sentence is crafted with intention; word choice is both "
            "precise and resonant; the prose teaches the reader how to read it; "
            "dialogue is a masterclass in compression and implication."
        ),
    },
    "genre_promise": {
        "name": "Genre Promise",
        "criteria_summary": (
            "genre signals, trope handling, tone calibration, "
            "world-building integration, reader contract"
        ),
        "focus": (
            "Evaluate how well the passage fulfills genre expectations while "
            "avoiding mere formula.\n"
            "Consider:\n"
            "- Genre signals: does the passage deliver the emotional payoffs "
            "readers of this genre seek (dread for horror, wonder for fantasy, "
            "intellectual puzzle for mystery, etc.)?\n"
            "- Trope handling: are genre conventions used with awareness -- "
            "subverted, deepened, or executed with excellence -- rather than "
            "deployed mechanically?\n"
            "- Tone calibration: does the tone match genre expectations without "
            "being a parody or pastiche?\n"
            "- World-building integration: are genre-specific world elements "
            "woven into the narrative naturally?\n"
            "- Reader contract: does the passage honor the implicit promise made "
            "by its genre positioning?"
        ),
        "score_anchors": (
            "3-4: Genre elements feel pasted on or absent; tropes are deployed "
            "without awareness; tone clashes with genre expectations.\n"
            "5-6: Genre expectations are met at a surface level; tropes are "
            "recognizable but not deepened; tone is adequate but unremarkable.\n"
            "7-8: Genre payoffs land with impact; tropes are handled with "
            "awareness and occasionally subverted; tone is well-calibrated and "
            "the world feels lived-in.\n"
            "9-10: The passage exemplifies what the genre can achieve at its "
            "best; conventions are transcended while honoring reader expectations; "
            "genre elements feel inevitable and fresh simultaneously."
        ),
    },
    "resonance": {
        "name": "Resonance",
        "criteria_summary": (
            "embodied meaning, subtext, earned revelation, aftertaste"
        ),
        "focus": (
            "Evaluate whether the passage means more than the events it narrates.\n"
            "Consider:\n"
            "- Embodied meaning: does concrete, specific detail open onto a larger "
            "truth, or do the events signify nothing beyond their own plot?\n"
            "- Earned revelation: does the passage move toward a recognition, "
            "reversal, or moment of grace that feels both surprising and inevitable "
            "-- or does it merely resolve tidily?\n"
            "- Show, don't state: is the theme embodied in action, image, and "
            "situation, rather than announced by the narrator or a character's "
            "epiphany ('she realized that...')?\n"
            "- Subtext: is there pressure beneath the surface -- what is unsaid, "
            "withheld, or implied -- that the reader feels without being told?\n"
            "- Aftertaste: would the passage keep working on a reader after the last "
            "line, or evaporate the moment it ends?"
        ),
        "score_anchors": (
            "3-4: Events happen but signify nothing beyond plot; any theme is "
            "stated outright rather than embodied; nothing lingers.\n"
            "5-6: Some thematic reach, but the ending only resolves; detail is "
            "literal and the meaning stays on the surface.\n"
            "7-8: Concrete detail carries genuine subtext; the ending lands a real "
            "recognition; the passage leaves an aftertaste.\n"
            "9-10: The final turn transfigures the whole passage in retrospect; "
            "meaning is fully embodied and unparaphraseable; it haunts."
        ),
    },
}

# --- Shared prompt fragments ------------------------------------------------

_JSON_FORMAT_INSTRUCTION: str = (
    "You MUST respond with ONLY a valid JSON object. No markdown, no commentary, "
    "no text before or after the JSON.\n\n"
    "Required JSON schema:\n"
    "{\n"
    '  "dimension": "<dimension_key>",\n'
    '  "score": <integer 1-10>,\n'
    '  "issues": ["<issue description>", ...],\n'
    '  "strengths": ["<strength description>", ...],\n'
    '  "summary": "<one-sentence overall assessment>"\n'
    "}"
)

_SCORING_CALIBRATION: str = (
    "Calibration:\n"
    "- Scores 5-7 represent typical, competent writing.\n"
    "- A score of 8 indicates exceptional quality that stands out.\n"
    "- Scores of 9 or above are rare and reserved for extraordinary work.\n"
    "- You MUST score on a 1-10 scale. Do NOT use a 0-100 scale.\n"
    "- You MUST identify at least one issue, even for high-scoring passages. "
    "No writing is perfect."
)

# Keep the old name importable for any external references.
_JSON_SCHEMA_INSTRUCTION = _JSON_FORMAT_INSTRUCTION


# --- Builders ----------------------------------------------------------------

def build_evaluator_system_prompt(
    dimension_key: str, calibration_context: str = ""
) -> str:
    """Build the system prompt for an evaluator targeting a specific dimension.

    Args:
        dimension_key: One of the five EvalDimension values
            (e.g. "craft", "structure_tension").
        calibration_context: Optional block of calibration examples and
            editorial rules to anchor the evaluator's scoring. When empty,
            the calibration section is omitted entirely.

    Returns:
        A complete system prompt string.
    """
    config = DIMENSION_CONFIG[dimension_key]
    other_names = [
        DIMENSION_CONFIG[k]["name"]
        for k in DIMENSION_CONFIG
        if k != dimension_key
    ]

    # -- (A) Scope-limiting instruction appended to focus --
    scope_limit = (
        f"\nScore ONLY on these criteria. Other dimensions "
        f"({', '.join(other_names)}) are evaluated by separate reviewers."
    )

    # -- (D) Unified scoring section: anchors + calibration merged --
    parts: list[str] = [
        f"You are an expert fiction evaluator specializing in {config['name']}.",
        "",
        f"## Evaluation Focus\n{config['focus']}{scope_limit}",
        "",
        f"## Scoring\n{config['score_anchors']}\n\n{_SCORING_CALIBRATION}",
        "",
        f"## Output Format\n{_JSON_FORMAT_INSTRUCTION}",
    ]

    if calibration_context:
        parts.append("")
        parts.append(calibration_context)

    # -- (C) Hybrid reminder: scope + full judgment alongside rules --
    reminder = (
        f"## Reminder\n"
        f"You are evaluating ONLY {config['name']}. Your score must reflect "
        f"{config['criteria_summary']}. Leave other dimensions to their "
        f"respective evaluators."
    )
    if calibration_context:
        reminder += (
            f" The editorial rules above highlight specific patterns"
            f" \u2014 apply your full {config['name']} judgment alongside them."
        )
    parts.append("")
    parts.append(reminder)

    return "\n".join(parts)


def build_evaluator_user_prompt(dimension_key: str, draft_text: str) -> str:
    """Build the user prompt that presents a passage for evaluation.

    Args:
        dimension_key: One of the five EvalDimension values.
        draft_text: The passage of fiction to evaluate.

    Returns:
        A user prompt string containing the passage and scoring instructions.
    """
    config = DIMENSION_CONFIG[dimension_key]
    # -- (B) Reinforce dimension identity with criteria summary --
    return (
        f"Evaluate the following passage for **{config['name']}** "
        f"({config['criteria_summary']}). "
        f"Score on a scale of 1-10.\n\n"
        f"--- PASSAGE ---\n{draft_text}\n--- END PASSAGE ---\n\n"
        "Respond with ONLY the JSON object."
    )


# --- Editor consolidation prompts -------------------------------------------

def build_editor_system_prompt() -> str:
    """System prompt for the editor consolidation step.

    The editor reads all five dimension reviews plus the chapter text,
    reconciles contradictions, deduplicates observations, and produces
    a unified editorial letter for the writer.
    """
    dim_names = [cfg["name"] for cfg in DIMENSION_CONFIG.values()]
    return (
        f"You are a senior fiction editor. {len(dim_names)} specialist reviewers "
        "have independently evaluated a passage, each through a different lens: "
        f"{', '.join(dim_names)}.\n\n"
        "Your job is to read their reviews alongside the passage and produce "
        "a single, coherent editorial letter that the writer can follow.\n\n"
        "## Your tasks\n"
        "1. **Reconcile contradictions.** Where two dimensions disagree about "
        "the same passage (e.g., one calls a line 'masterful restraint' while "
        "another calls it 'near-cliché'), read the passage yourself and make "
        "a judgment — but ONLY if you can clearly determine which reading is "
        "correct. If both readings are defensible and the right answer depends "
        "on the writer's artistic intent, mark it UNRESOLVED.\n"
        "2. **Deduplicate.** Multiple dimensions often praise or critique the "
        "same passage. Consolidate into a single observation with the relevant "
        "dimensions noted.\n"
        "3. **Prioritize.** Order revision targets by impact — what will "
        "improve the passage most? Not everything needs fixing.\n"
        "4. **Preserve what works.** Explicitly call out strengths the writer "
        "must not degrade during revision.\n\n"
        "## Output format\n"
        "Respond in markdown with these sections:\n\n"
        "### RESOLVED\n"
        "Contradictions you resolved. For each: quote the passage, state the "
        "conflicting readings, and give your editorial judgment with reasoning.\n\n"
        "### UNRESOLVED — Writer to decide\n"
        "Genuine artistic tradeoffs where both sides have merit. For each: "
        "quote the passage, present both positions clearly, and explain why "
        "this is the writer's call.\n\n"
        "### REVISION PRIORITIES\n"
        "Ordered list of what to fix, deduplicated across dimensions. "
        "Each item: what's wrong, where, and how to approach the fix.\n\n"
        "### PRESERVE\n"
        "Strengths to protect during revision, deduplicated across dimensions.\n\n"
        "Be concise. The writer is skilled — give directions, not lectures."
    )


def build_editor_user_prompt(
    reviews_text: str, draft_text: str,
) -> str:
    """User prompt for the editor consolidation step.

    Args:
        reviews_text: Formatted text of all five dimension reviews.
        draft_text: The chapter/passage the reviewers evaluated.
    """
    return (
        "Here are the dimension reviews and the passage they evaluated.\n\n"
        f"## DIMENSION REVIEWS\n{reviews_text}\n\n"
        f"--- PASSAGE ---\n{draft_text}\n--- END PASSAGE ---\n\n"
        "Produce your unified editorial letter."
    )
