# Taste-Calibrated Writer-Editor Harness — Design Spec

**Date:** 2026-03-25
**Status:** Draft — pending review
**Approach:** Staged rollout (3 phases), each phase a natural stopping point

---

## Problem

Ghost Writer's writer and editor agents produce competent but generic output. Two root causes:

1. **The writer defaults to safe, modal prose.** LLMs converge on the most probable output — predictable metaphors, stock character reactions, formulaic structure. The writing is correct but boring.

2. **The editor evaluates without calibrated taste.** Reviews are generic editorial feedback, not grounded in the user's specific preferences. The editor can't distinguish between "technically fine" and "this is the kind of writing I want." No lookback capability means continuity errors pass undetected.

**Primary goal:** Make the writer bolder and the editor sharper, calibrated to the user's taste.
**Secondary goal:** Catch continuity errors through verified lookback against established story facts.

---

## Sources

Two research inputs drive this design:

1. **Anthropic harness design article** ([link](https://www.anthropic.com/engineering/harness-design-long-running-apps)) — generator-evaluator separation, focused sequential passes, grading criteria that steer output quality, evaluator calibration through few-shot examples.

2. **Harvard RD (Recoding-Decoding) method** ([paper](https://arxiv.org/html/2603.19519v1), [project page](https://gking.harvard.edu/quest)) — stochastic diversity injection at the prompt level. Injects random priming phrases and diverting tokens to push the model off its modal decoding path. Produces 161-244% diversity increase while maintaining 0.97 relevance. Applied without model internals — pure prompt-level intervention.

**Complementary roles:** RD makes the writer bolder (wider generation). Calibrated evaluation makes the editor sharper (tighter judgment). Together they address both boring writing AND bad writing.

---

## Architecture Decisions

### Storage: MongoDB + Hindsight dual-write

- **MongoDB** — system of record for CRUD/UI. Users browse, edit, score, manage rules and examples through the Ghost Writer interface.
- **Hindsight** — system of record for agent retrieval. Writers and editors recall relevant calibration data at runtime via Hindsight's `recall()` (semantic + keyword + temporal) and `reflect()` (synthesis with structured output).
- **Dual-write** — every calibration example and editorial rule is written to both systems. MongoDB for human management, Hindsight for agent recall. MongoDB is the source of truth; Hindsight is best-effort. If Hindsight write fails, log a warning and continue — the data is safe in MongoDB and can be re-indexed.

**Rationale:** MongoDB serves structured queries (filter by dimension, score range, scope). Hindsight serves relevance queries (find examples similar to this passage, recall continuity facts related to a character claim). Different interaction patterns, same data.

### Multi-genre projects

Projects have `genre: List[str]` (multiple genres). Calibration data handles this as follows:
- `CalibrationExample.genre` is a single genre tag (`str | null`). A passage relevant to multiple genres gets one document per genre, or `null` for universal examples. This keeps queries simple.
- `EditorialRule.scope.genre` is a single genre tag. Genre-scoped rules are recalled when ANY of the project's genres match.
- When assembling evaluation context, rules and examples are recalled for the union of all project genres.

### Remove editor_personas.py

The 6 genre-specific editor personas (Campbell, Carter, Perkins, Enderlin, Lish, Datlow) are replaced by calibration rules and scored examples. The personas were hardcoded editorial taste — the calibration system is the dynamic, user-tuned version.

**Action:** Delete `backend/app/agents/editor_personas.py` in Phase 1. The `editor_system_prompt()` function in `prompts.py` is updated to load applicable rules and examples from Hindsight instead of loading a persona.

### Migrate rubrics from code to MongoDB

The existing rubrics in `config/rubrics.py` (6 genres x 5-6 criteria with tiered guidance) are the same kind of data as editorial rules. Move them to MongoDB as seed data — pre-populated `EditorialRule` records with `scope.level: genre`. Editable in the same UI as user-created rules.

**Action:** Create a migration script that converts each `Criterion` in `config/rubrics.py` to `EditorialRule` documents in MongoDB. Delete `config/rubrics.py` after migration.

---

## 5 Evaluation Dimensions

All evaluation — rules, calibration examples, scoring — is organized around 5 dimensions:

| Dimension | What it measures | Weight varies by genre |
|---|---|---|
| **Structure & Tension** | Scene turns (McKee value shifts), pacing, stakes escalation, causal logic | Heaviest in thrillers |
| **Character & Agency** | Costly choices driving plot, earned motivations, emotional proportionality | Heaviest in romance |
| **Voice & Originality** | Distinctive prose, fresh imagery, anti-generic, character-specific dialogue | Heaviest in literary fiction |
| **Craft** | Show-don't-tell, dialogue subtext, sensory detail, prose rhythm, active verbs | Universal baseline |
| **Genre Promise** | Genre-specific conventions and obligatory moments fulfilled | Heaviest in fantasy (world consistency) |

Dimensions 1-4 are universal (every genre needs them, weights shift). Dimension 5 is entirely genre-specific — its scoring criteria swap out based on the project's genre.

---

## Two-Tier Calibration Data

### Tier 1: Few-shot calibration examples (passage-level)

Scored passages with annotations, used for local quality dimensions (Voice & Originality, Craft, and passage-level aspects of Structure, Character, Genre). The evaluator sees these as taste anchors — "the user scored this passage a 3, this similar one a 9."

**Best for:** Voice, Craft, dialogue, prose quality — qualities that live in sentences and paragraphs.

### Tier 2: Rule-based contracts (arc-level)

Editorial rules with penalty scoring for arc-level dimensions. Rules can't be demonstrated in a few lines of prose — a great plot twist is built over chapters. Instead, rules describe what to check and what to penalize.

**Rule types:**

| Type | Example | How it works |
|---|---|---|
| **Deduction rule** | "Drop 2 points on Structure when a character makes an 'out of the blue' statement of fact, leaving the reader wondering 'how did he know that?' instead of 'that was a great bomb to drop'" | Editor applies penalty when condition is detected |
| **Lookback-triggered rule** | "When a character asserts a fact about a past event, verify against continuity" | Editor queries Hindsight `recall()` + MongoDB entity registry, flags unverified/contradicted claims |
| **Positive guidance** | "A chapter earns a 9 on Character Agency when the protagonist makes a choice that costs them something previously established as important" | Editor uses as scoring anchor |

**Best for:** Structure & Tension, Character & Agency — qualities that emerge from accumulated narrative, not single passages.

---

## Data Model

### CalibrationExample (MongoDB collection: `calibration_examples`)

```
CalibrationExample:
  id: ObjectId
  passage: str                    # the text itself
  dimension: enum                 # structure_tension | character_agency |
                                  # voice_originality | craft | genre_promise
  score: float (1-10)            # user's score
  annotation: str                 # why this score
  provenance: {
    source_type: enum             # craft_book | web_mined | user_scored |
                                  # ai_proposed
    source_name: str              # "Stein on Writing, Ch.4" or "Draft Ch.7"
    source_url: str | null        # if web-sourced
    project_id: ObjectId | null   # if scored from a draft
    chapter_number: int | null    # if scored from a specific chapter
  }
  genre: str | null               # if genre-specific, null = universal
  created_at: datetime
  updated_at: datetime
  embedding_id: str | null        # Hindsight document ID
```

### EditorialRule (MongoDB collection: `editorial_rules`)

```
EditorialRule:
  id: ObjectId
  rule: str                       # the rule text
  dimension: enum                 # which dimension
  rule_type: enum                 # deduction | lookback_trigger |
                                  # positive_guidance
  penalty_points: float | null    # for deduction rules
  scope: {
    level: enum                   # universal | genre | project | chapter
    genre: str | null
    project_id: ObjectId | null
    chapter_number: int | null
  }
  examples: [str]                 # optional inline examples
  active: bool                    # can be disabled without deleting
  created_at: datetime
  updated_at: datetime
  embedding_id: str | null        # Hindsight document ID
```

Both collections dual-write to Hindsight via `retain()` with metadata tags for dimension, scope, score range.

### Data Model Constraints

**Passage length limit:** Calibration example passages should be 50-500 words (roughly 75-750 tokens). Shorter passages lack context for meaningful evaluation. Longer passages dilute the signal and inflate token budgets. The UI enforces this range on submission.

**MongoDB indexes:**
- `calibration_examples`: compound index on `{dimension, score, genre}`, index on `{provenance.project_id}`, index on `{provenance.source_type}`
- `editorial_rules`: compound index on `{scope.level, dimension, active}`, index on `{scope.genre}`, index on `{scope.project_id, scope.chapter_number}`

**Dual-write failure policy:** MongoDB is the source of truth. If the Hindsight `retain()` call fails after a successful MongoDB write, log a warning and continue. A background reconciliation process can re-index MongoDB records that lack an `embedding_id`. This matches the existing pattern in `memory_service.py`.

**Provenance source_type assignment:**
- `craft_book` — passage attributed to a specific published book (even if found via web search)
- `web_mined` — passage from reader reviews, writing forums, online analyses without a specific book attribution
- `user_scored` — passage selected inline from a Ghost Writer draft by the user
- `ai_proposed` — passage generated by the AI during mining as a constructed example (not sourced from existing text)

### Rubric Migration Mapping

Each `Criterion` in `config/rubrics.py` has three tiers: `guidance_5_7`, `guidance_8`, `guidance_9_plus`. These map to `EditorialRule` documents as follows:

**Example: "Scientific Plausibility" (Science Fiction rubric)**

| Criterion tier | Becomes EditorialRule |
|---|---|
| `guidance_5_7` (what earns typical) | `positive_guidance` rule: "Science fiction scores 5-7 on Genre Promise when scientific elements are internally consistent even if not rigorously explained" |
| `guidance_8` (what earns exceptional) | `positive_guidance` rule: "Science fiction earns an 8 on Genre Promise when scientific concepts are explored with rigor AND their implications drive character decisions" |
| `guidance_9_plus` (rare benchmark) | `positive_guidance` rule: "Science fiction earns a 9+ on Genre Promise when the science is so well-integrated that removing it would collapse the entire narrative — the story could not exist without its scientific premise" |

Each `Criterion` produces 3 `EditorialRule` documents (one per tier), all with `scope.level: genre` and `scope.genre` set to the rubric's genre. The `dimension` maps from the criterion's name to the closest of the 5 evaluation dimensions.

---

## Phase 1: Calibration Infrastructure + Enhanced Evaluator

*No orchestrator restructuring. Enriches existing 4-call workflow.*

### 1.1 Mining Workflow (Claude Code Sessions)

Two channels feed the calibration store:

**Channel A: Batch search + interactive scoring (Claude Code)**

User kicks off a session: "Mine Voice & Originality examples from Stephen King's On Writing."

1. **Batch search** — AI runs parallel web searches across craft books, reader analyses, writing forums, published breakdowns. Collects 10-20 candidate passages with proposed dimension, score, and annotation.

2. **Interactive review** — candidates presented one at a time:
   ```
   CANDIDATE 3/17 | Dimension: Voice & Originality | Proposed: 8/10
   Source: Stephen King, On Writing (Ch. 7)

   PASSAGE:
   "I believe the road to hell is paved with adverbs, and I will
   shout it from the rooftops."

   ANNOTATION:
   Strong authorial voice — declarative, opinionated, memorable.

   Your call: [score 1-10] [adjust dimension] [edit annotation] [skip] [stop]
   ```

3. **User response options:** score (override), adjust dimension, edit annotation, skip, stop.

4. **Accepted examples** written to MongoDB + Hindsight in one operation.

**Mining sources by dimension:**

| Dimension | Sources |
|---|---|
| Voice & Originality | Craft books on style (King, Stein, Gardner), Goodreads reviews, "best opening lines" lists |
| Craft | Browne & King before/after pairs, "show don't tell" examples, dialogue craft breakdowns |
| Structure & Tension | Story Grid scene teardowns, McKee value-shift analyses, thriller pacing breakdowns |
| Character & Agency | Character arc analyses, "best character moments in fiction" reader lists, craft chapters on motivation/choice |
| Genre Promise | Genre-specific reader expectations, Shawn Coyne obligatory scenes lists, convention breakdowns |

**Channel A runtime environment:**

Channel A runs as a Claude Code session — interactive terminal, not a Ghost Writer backend endpoint. The interaction pattern (present one at a time, user reacts with score/adjust/skip/stop) is a CLI conversation, not a REST API.

To write to MongoDB + Hindsight, Channel A uses a dedicated CLI script (`backend/scripts/calibration_import.py`) that the Claude Code session calls via Bash. The script accepts a JSON payload (passage, dimension, score, annotation, provenance) and performs the dual-write. This keeps database access in Python code (not in the Claude Code session directly) and reuses existing connection setup.

Alternatively, Channel A can call the Ghost Writer backend's CRUD API endpoints (built in Section 1.2) via `curl` or `httpx`. This is simpler if the backend is running during mining sessions.

**Channel B: Inline passage scoring (Ghost Writer UI)**

During normal writing/review, user selects text in any draft, assigns dimension + score (1-10) + optional annotation, submits. Saved as `CalibrationExample` with `source_type: user_scored`, project/chapter auto-populated. Dual-write to Hindsight.

This is the "taste evolves" channel — every draft review grows the calibration dataset.

### 1.2 Ghost Writer UI

**Inline passage scorer (on draft review pages):**
1. Select text in rendered draft
2. Floating toolbar: "Score This Passage"
3. Panel: dimension dropdown, score slider (1-10), annotation field, submit
4. Saves with provenance auto-populated from current context

**Rules management page:**
- Scope filter tabs: Universal | Genre | Project | Chapter
- Dimension filter dropdown
- Rules list: rule text, dimension badge, type badge (deduction/lookback/positive), penalty points, active/inactive toggle
- Add / Edit / Delete operations
- Seed data from migrated rubrics pre-populated

**Calibration examples browser:**
- Dimension filter
- Score range filter (slider)
- Source filter (craft_book / web_mined / user_scored / ai_proposed)
- List view: passage preview, dimension badge, score, source, date
- Detail view: full passage, annotation, provenance, edit score/annotation, delete

### 1.3 Writer Prompt Enhancement

New function `assemble_writer_context()` runs before each writer call:

1. **Quality anchors** — recall from Hindsight: calibration examples scored 7+ that are semantically similar to the scene being drafted. Shown as "aim here" tone anchors — NOT low-scored examples (don't prime the writer with bad prose).

2. **Positive guidance rules** — recall from Hindsight: applicable rules filtered by scope (universal + genre + project + chapter). Only positive guidance and project/chapter directives — NOT deduction rules.

3. **Continuity context** — recall from Hindsight: established facts, open foreshadowing, character states, entity relationships. Writer drafts WITH this context to avoid continuity errors at generation time.

### 1.4 Evaluator Prompt Enhancement

New function `assemble_evaluation_context()` runs before each editor call:

1. **Full-range calibration examples** — recall from Hindsight: examples across the full 1-10 score range, semantically similar to the draft passage. Top 3-5 per dimension. The editor sees the spectrum — what a 3 looks like AND what a 9 looks like.

2. **All applicable rules** — recall from Hindsight: universal + genre + project + chapter rules. Deduction rules formatted as: "RULE: Drop N points on [dimension] when [condition]."

3. **Continuity lookback** — extract character assertions and factual claims from the draft. Query Hindsight `recall()` for semantic matches + MongoDB entity registry for structured verification. Classify each as:
   - **Verified** — established in prior chapters
   - **Unverified** — no record found, flagged to editor
   - **Contradicted** — conflicts with established fact, flagged to editor

**Claim extraction approach:** Folded into the editor review prompt as additional instructions, NOT a separate LLM call. The editor is instructed to identify character assertions of fact as part of its review and check them against the continuity context provided. This keeps the 4-call workflow intact. The continuity context (from Hindsight recall + entity registry) is pre-assembled and injected — the editor checks claims against that context, not against a live database query.

**Token budget (worked example):**
- Calibration examples: 5 dimensions x 3 examples x 300 tokens avg = 4,500 tokens
- Rules: 15 applicable rules x 50 tokens avg = 750 tokens
- Continuity context: ~1,000 tokens (entity states, open foreshadowing, recent events)
- Total overhead: ~6,000-7,000 tokens per editor call
- With a 5,000-word chapter draft (~7,500 tokens) + system prompt (~1,500 tokens): total ~15,000-16,000 tokens. Well within Opus context window (200K+). Calibration passage length limit (50-500 words) keeps the example budget bounded.

### 1.5 Lookback Integration

During `assemble_evaluation_context()`:

1. Query Hindsight `recall()` with character names and key nouns from the draft — retrieves relevant continuity facts
2. Query MongoDB entity registry for structured character state (knowledge, relationships, locations)
3. Assemble a "continuity brief" combining both sources — what's established, who knows what, who was where
4. Inject the continuity brief into the editor review context
5. Editor instructions include: "When a character asserts a fact about past events, verify it against the continuity brief. Flag any assertion not supported by established continuity."
6. Editor applies relevant deduction rules (e.g., "Drop 2 points for unearned revelations")

**Note:** Hindsight's `retain()` automatically extracts entities and relationships from retained text. Over time, as more chapters are retained, Hindsight's internal representations grow richer. However, the MongoDB entity registry remains the authoritative source for structured character state (explicitly updated after each chapter approval). Both are queried; MongoDB for precision, Hindsight for breadth.

### 1.6 Remove editor_personas.py + Migrate rubrics

- Delete `backend/app/agents/editor_personas.py` and its export `get_genre_specific_editorial_prompt()`
- Update `editor_system_prompt()` in `prompts.py` to load rules/examples from Hindsight instead of loading a persona. Callers of `get_genre_specific_editorial_prompt()` are redirected to the new `assemble_evaluation_context()` path.
- Migration script: `config/rubrics.py` criteria → `EditorialRule` documents in MongoDB (3 rules per criterion, see Rubric Migration Mapping above)
- Delete `config/rubrics.py` after migration verified
- Dual-write migrated rules to Hindsight

### 1.7 Existing workflow unchanged

4-call loop stays: draft → review → revise → final review (Call 4 as human decision signal). The calls are enriched with calibration context but the flow doesn't change.

---

## Phase 2: Deeper Iteration Loops + Agent Teams (depends on Phase 1)

*Restructures the review loop. Requires Phase 1 calibration data to be meaningful.*

### 2.1 Agent Team Review Loop (target architecture, spike required)

Replace sequential CLI calls with a Claude Code agent team:

**Team composition:**
- Structure & Tension Evaluator (teammate)
- Character & Agency Evaluator (teammate)
- Voice & Originality Evaluator (teammate)
- Craft Evaluator (teammate)
- Genre Promise Evaluator (teammate)
- Writer (teammate)

**Flow:**
1. Orchestrator spawns agent team with draft + calibration context
2. All 5 evaluators review draft simultaneously, each through their dimension's lens
3. Evaluators share findings and challenge each other's scores ("that's not a Voice issue, it's a Character issue")
4. Synthesized feedback delivered to Writer teammate
5. Writer revises once with the complete, debated feedback (solves competing priorities problem)
6. Evaluators re-score the revision
7. Holistic final review: if score < 8, trigger another revision + re-evaluation
8. Results returned to orchestrator

**Advantages over sequential passes:**
- Parallel review (wall-clock time drops from ~12 calls to ~3 rounds)
- Cross-dimension dialogue (issues often span dimensions)
- Challenge and refine (evaluators catch each other's blind spots)
- Writer in the conversation (hears full editorial discussion)
- Single revision pass (no competing priorities from 5 separate revisions)

**Required spikes before implementation:**
- Can FastAPI backend spawn and manage an agent team programmatically?
- Does in-process mode work well on Windows?
- Actual token cost and wall-clock time for a 5+1 team reviewing a chapter?
- **Cross-dimension conflict spike:** Generate 3-5 chapters using the current fallback path (isolated evaluators + mechanical merge). Inspect the `revision_feedback` for contradictory instructions across dimensions (e.g., structure says "cut the monologue for pacing" while character_agency says "the monologue is a strength"). If conflicts are frequent, this validates the agent team approach — the evaluators need to debate before the writer revises. If conflicts are rare, the current fallback may be sufficient and the agent team is a lower-priority upgrade. An intermediate option: send the writer the full 5 dimension reviews (not just failing ones) and let Opus resolve tensions during revision, avoiding a separate meta-review call.

**Fallback:** If spike fails, use sequential dimension-focused passes via ClaudeCliProvider:

1. Writer drafts (Call 1, same as Phase 1)
2. For each of the 5 dimensions, run an evaluator call with dimension-specific system prompt + that dimension's calibration examples and rules (Calls 2-6)
3. Each evaluator returns a dimension score (1-10) + issues
4. **Adaptive skipping:** if a dimension scores 7+, skip its revision. Only revise for dimensions scoring below 7
5. Writer revises with combined feedback from all below-threshold dimensions (Call 7)
6. Re-score only the revised dimensions (Calls 8-N)
7. Holistic final review (Call N+1): if overall score < 8, trigger another revision cycle

This trades the agent team advantages (cross-dimension dialogue, writer in conversation) for simplicity and reliability. The evaluators cannot challenge each other's findings — they work in isolation. The writer gets a merged feedback list rather than hearing the editorial discussion. But each dimension still gets focused evaluation with its own calibration data, which is the core improvement over Phase 1's single undifferentiated review.

### 2.2 Chapter Contracts

New data structure (on `OutlineItem` or standalone `ChapterContract`). Before drafting, success criteria are established for the chapter:
- What emotional beats must land
- Which plot threads advance
- What foreshadowing to plant
- What the chapter's narrative function is in the arc

Evaluators grade against the contract, not just generic quality.

### 2.3 Multi-Chapter Retrospective

Periodic evaluator (every 3-5 chapters) with wider context window:
- Is the emotional trajectory building or plateauing?
- Are planted seeds still viable?
- Does cumulative character behavior feel coherent?
- Is pacing across the act working?

Different evaluator, different prompt, different cadence. Scores trajectory and accumulation, not line-level craft.

### 2.4 Lookback Learning Loop

When user flags a continuity error that lookback should have caught:
1. Stored as a learning event in MongoDB
2. Periodic Hindsight `reflect()` across accumulated misses
3. System identifies patterns in what's being missed
4. Generates new lookback rules or refines recall queries
5. Reduces same class of errors over time

---

## Phase 3: RD Creativity Injection + Taste Evolution (depends on Phase 2)

*Makes the writer bolder. Requires Phase 2 evaluator to catch wild swings.*

### 3.1 RD (Recoding-Decoding) Implementation

**Validation spike required** before full implementation. The Harvard paper's results (161-244% diversity increase, 0.97 relevance) were measured on their specific benchmarks, not on creative fiction via Claude Opus. The spike should: apply RD to a single chapter draft, compare diversity and quality against a non-RD draft of the same chapter, and validate that the technique transfers to this domain before building the full infrastructure.

Modify writer draft prompts to include stochastic diversity injection:
- Random priming phrases ("Related to [RANDOM NOUN]") prepended before generation
- Random 3-letter diverting tokens inserted at sentence starts
- Grammar-correction post-processing step (correct grammar, do NOT fact-correct — that would revert creativity)
- Configurable intensity per project or per chapter

### 3.2 Continuous Taste Evolution

As user scores more passages from their own drafts, the calibration dataset grows. The evaluator's taste sharpens over time with more grounded examples from the user's actual preferences.

### 3.3 A/B Comparison Tooling

Generate a chapter with RD on vs. off. Compare scores and user's preference. Validates whether RD is producing better raw material for the evaluator to refine.

---

## Phase 4: Adaptive Rule Discovery & Self-Governance (depends on Phase 1 + Phase 2)

*Makes the calibration system learn from use. Editor feedback and user-scored examples generate candidate rules automatically. A governance loop ensures rule quality stays high and context window stays lean.*

### 4.1 Data Sources for Rule Discovery

Two existing Hindsight streams feed the discovery process:

1. **Editor feedback** (already persisted via `_persist_editorial_guidance`): Issue fixes and rewrite priorities from every concept, outline, and chapter review. Stored as editorial notes in Hindsight with project/chapter/source_type tags.

2. **User-scored examples** (already persisted via `retain_calibration` dual-write): Passages the user scores via InlineScorer or imports via CRUD. Stored in both MongoDB `calibration_examples` and the Hindsight `calibration_data` bank.

### 4.2 Rule Discovery Process

**Trigger:** Runs after each editor review pass (concept, outline, or chapter). Also runs when a user adds a new scored example via InlineScorer.

**Step 1 — Pattern extraction via Hindsight `reflect()`:**
- Reflect across recent editorial notes (last N reviews) to identify recurring craft issues the editor flags repeatedly.
- Reflect across user-scored examples to identify patterns in what the user consistently penalizes (low scores) and rewards (high scores).
- Extract candidate rule text + the evidence (which reviews/examples support it).

**Step 2 — Deduplication gate:**
- Semantic similarity check against all existing active rules via Hindsight recall on the `calibration_data` bank.
- If cosine similarity > 0.85 with any existing rule → reject as duplicate.
- If the candidate is a more specific version of an existing rule → flag as potential revision to existing rule, not a new rule.

**Step 3 — Value gate (apply Selection Rubrics, see 4.4):**
- Score the candidate against each selection rubric.
- Reject if the candidate fails the value threshold (see rubric details below).
- This prevents generic "good writing is good" rules from entering the queue.

**Step 4 — Queue management (max 5 pending):**
- If fewer than 5 rules in the pending queue → add the candidate.
- If 5 already in queue → compare the new candidate's evidence strength against the weakest queued rule. Replace only if the new candidate has strictly stronger evidence.
- After updating the queue, run the Revision/Removal process (4.3) against existing active rules.

### 4.3 Existing Rule Revision & Removal

After each queue update, the system evaluates all active rules:

**Revision candidates:**
- Hindsight `reflect()` across recent editor feedback + user examples for each active rule.
- If user examples consistently contradict a rule's guidance (e.g., rule says "one metaphor per emotion" but user scores 9.0 on a passage with layered metaphors), flag the rule for revision.
- Proposed revision enters the pending queue (counts toward the 5-rule limit).

**Removal candidates (apply Removal Rubrics, see 4.5):**
- If a rule has never been triggered/cited in the last 20 editor reviews → flag as potentially low-value.
- If user-scored examples consistently conflict with the rule → flag for removal.
- Removal proposals also enter the pending queue for user review.

### 4.4 Selection Rubrics (for adding new rules)

Each candidate rule is scored against these rubrics. A rule must pass at least 2 of 5 to enter the queue.

| Rubric | Description | Evidence required |
|--------|-------------|-------------------|
| **R1: Addresses known Opus weakness** | Rule targets a documented LLM writing failure mode (e.g., thought verbs, on-the-nose dialogue, theme-stating, AI voice markers, metaphor stacking). | Research reference or 3+ editor flags for the same pattern. |
| **R2: Reflects strong user examples** | Rule codifies a pattern visible in user-scored examples — either consistent penalties (scores ≤ 4) or consistent rewards (scores ≥ 8) on the same dimension. | 3+ user-scored examples with consistent scoring pattern on the same craft issue. |
| **R3: Actionable and specific** | Rule describes a concrete, detectable condition — not an abstract quality aspiration. Editor can apply it as a yes/no check, not a subjective impression. | Rule text contains a specific trigger condition ("when X occurs") not a quality gradient ("writing should be good"). |
| **R4: Non-redundant signal** | Rule adds calibration signal that no existing rule covers. It shifts Opus's behavior in a direction the current rule set doesn't address. | Cosine similarity < 0.7 with all existing active rules. |
| **R5: Editor frequency** | The pattern this rule addresses has been flagged by the editor in ≥ 3 separate reviews across ≥ 2 different projects or chapters. | Editor note frequency count from Hindsight. |

### 4.5 Removal Rubrics (for retiring existing rules)

Active rules are periodically evaluated. A rule is flagged for removal if it triggers 2 of 4 removal rubrics.

| Rubric | Description | Evidence required |
|--------|-------------|-------------------|
| **X1: User examples conflict** | User-scored examples consistently demonstrate the opposite of what the rule prescribes, suggesting the user's taste has diverged from the rule. | 3+ user examples scoring ≥ 8 on passages that violate the rule. |
| **X2: Never triggered** | Rule has not been cited or applied by the editor in the last 20 review passes, suggesting it addresses a problem that doesn't occur. | Zero editor references in last 20 reviews. |
| **X3: Opus already compliant** | Research or editor feedback shows Opus consistently follows this rule without being told — the rule is not shifting behavior. | Zero violations detected in last 20 reviews while rule was active. |
| **X4: Superseded** | A newer, more specific rule covers the same ground more effectively. | Cosine similarity > 0.8 with a newer active rule that has stronger evidence. |

### 4.6 Rubric Self-Consistency Check

**Trigger:** Runs after each batch of user-scored examples (e.g., after 5+ new examples added).

**Process:**
1. For each selection rubric (R1–R5) and removal rubric (X1–X4), reflect across all user-scored examples.
2. If a rubric's logic would reject rules that the user's scoring patterns clearly want (or retain rules the user's patterns clearly don't want), flag the rubric as conflicting.
3. Propose rubric revision or removal — displayed to the user alongside the pending rule queue for approval.

This prevents the meta-governance from drifting away from the user's evolving taste.

### 4.7 Frontend: Pending Rules Queue

**Location:** New "Pending" tab in the Calibration page, alongside Rules and Examples.

**For each pending rule:**
- Rule text, dimension, proposed type (deduction/guidance), evidence summary
- Source indicator: "Editor pattern" or "User example pattern" or "Revision to existing rule" or "Removal proposal"
- Evidence detail: links to the specific editor notes or scored examples that generated it
- Actions: **Activate** (moves to active rules), **Edit** (modify before activating), **Dismiss** (permanently reject — stored so the system doesn't re-propose it)

**For rubric conflicts (when detected):**
- Displayed as a separate alert section above the pending queue
- Shows the rubric, the conflicting evidence, and proposed revision
- Actions: **Accept revision**, **Keep rubric as-is**, **Remove rubric**

### 4.8 Infrastructure

| Component | Role |
|-----------|------|
| `backend/app/services/rule_discovery.py` | Pattern extraction via Hindsight reflect, dedup gate, value gate, queue management |
| `backend/app/services/rule_governance.py` | Revision/removal evaluation, rubric self-consistency check |
| `backend/app/models/calibration.py` | Add `PendingRule` model with status enum (pending/activated/dismissed), evidence references, source indicator |
| `backend/app/routers/calibration.py` | New endpoints: `GET /calibration/pending-rules`, `PATCH /calibration/pending-rules/{id}` (activate/edit/dismiss) |
| `backend/app/agents/orchestrator.py` | Hook rule discovery after each editor review pass |
| `frontend/src/pages/CalibrationPage.tsx` | Add "Pending" tab |
| `frontend/src/components/PendingRulesQueue.tsx` | Queue display with evidence, actions, rubric conflict alerts |
| Hindsight | `reflect()` across editorial notes bank + calibration_data bank |
| MongoDB | New `pending_rules` collection, new `dismissed_rules` collection (prevents re-proposal) |

---

## Phase 5: AI Scientist-Inspired Enhancements

*Ideas from "Towards End-to-End Automation of AI Research" (Lu et al., Nature 2026), adapted for fiction writing. Researched 2026-03-27.*

### 5.1 Compute-Quality Tiers + Auto-Scaling — APPROVED

Three-tier quality dial (Quick Draft / Standard / Premium) that trades compute for fiction quality. Key insight from the paper: the log-linear compute-quality relationship means best-of-N draft variants beat deeper revision cycles.

- **Quick Draft:** 1 write, 5 evals, 0-1 revision. ~$0.30-0.50/chapter.
- **Standard:** 1 write, 5 evals, 2 revisions, jazz for key chapters. ~$0.50-1.00/chapter.
- **Premium:** Best-of-2 drafts, 10 evals, 5-round jazz, 3 revisions. ~$1.50-2.50/chapter.
- **Auto-scaling:** Start Standard, escalate to Premium if first eval scores below 6.0. Most chapters won't trigger escalation.
- **Outline-derived importance:** Auto-assign tiers based on plot thread convergence, emotional beat intensity, story position. User overrides available.
- **Hard cap:** 3 revision cycles max. When revision stalls (< 0.5 point improvement), regenerate rather than revise.

### 5.2 Tree Search over Draft Variants — NEEDS DATA

Generate 2-3 structurally different chapter drafts (different opening strategy, POV distance, tension architecture) and select the best via existing 5-dimension evaluator. Recommended config: breadth-3, depth-2, aggressive pruning → 6-9 nodes per chapter.

**Deferred until:** 3-5 chapters have been generated with the standard pipeline to establish baseline quality scores and identify whether single-draft variance is a real problem. If most chapters pass Standard on first attempt, tree search adds cost without proportional benefit.

### 5.3 Novelty Check on Concept Pitches — NEEDS DATA

After generating concept pitches, check each against published fiction via Google Books API + Open Library, with LLM-as-judge (not embedding distance alone). Output is comparative: "Here are the 3 most similar published works and here's what makes yours different." Advisory, not gating.

**Deferred until:** 5+ concept generation sessions have been completed to understand whether users are encountering novelty problems. If concepts are already sufficiently original, the feature adds latency without value.

### 5.4 MAP-Elites Concept Archive — NEEDS DATA

Replace one-shot 3-pitch generation with iterative MAP-Elites exploration across tone, scope, and narrative drive axes. 5-iteration sprint produces 15 pitches covering 40% of concept space. User stars favorites for directed exploration.

**Deferred until:** User feedback on concept generation quality. If 3 one-shot pitches consistently include a viable option, the archive is over-engineering. If users frequently reject all 3 and request regeneration, the archive addresses a real problem.

---

## Phase 5: Adversarial Debate for Concept Generation (spike required)

*Replaces the sequential writer-editor handoff with parallel adversarial investigation. Requires spike to validate that debate produces meaningfully different concepts from the current approach.*

### Problem with current approach

The concept workflow uses sequential role-swapping: writer drafts → editor reviews → writer revises → editor validates. All 4 calls share a session, so each step is anchored to the previous one's framing. The editor reviews what it was given rather than challenging whether the framing was right in the first place. This produces locally optimized concepts (polished version of the first idea) rather than globally explored ones (best idea from a space of alternatives).

### Adversarial debate pattern

Inspired by the multi-agent debate technique: spawn independent agents with different creative hypotheses, have them critique each other's approaches, and let the strongest survive. Each agent's job is not only to develop its own theory but to explicitly challenge the others'.

**Key mechanism:** Sequential investigation suffers from anchoring — once one theory is explored, subsequent investigation is biased toward it. With multiple independent investigators actively trying to disprove each other, the theory that survives is much more likely to be the strongest.

### Proposed spike

1. Given the same project description, spawn 3-5 independent concept agents, each with a different creative constraint or thematic lens (e.g., "maximize internal character conflict", "maximize world-building novelty", "maximize thematic ambiguity").
2. Collect their draft concepts.
3. Run a debate round: each agent critiques the other concepts and defends its own, citing specific weaknesses and strengths.
4. A moderator agent synthesizes the debate into a final concept that incorporates the strongest surviving elements.
5. Compare the debate-generated concept against a standard sequential concept for the same project description. Evaluate on thematic depth, originality, and internal coherence.

**Success criteria:** The debate concept is measurably more original or thematically complex than the sequential concept, without sacrificing coherence. If the spike shows no meaningful difference, the current approach is sufficient.

**Cost consideration:** 3-5 parallel Opus calls + debate rounds will cost 3-5x more per concept generation. The spike should also measure whether the quality improvement justifies the cost.

---

## What's NOT in scope

- Changing the `ClaudeCliProvider.chat()` interface — `assemble_writer_context()` and `assemble_evaluation_context()` produce text that is injected into existing prompt template functions. The orchestrator adds new pre-call steps but the provider's API surface is unchanged.
- Automated taste inference without user approval — Phase 4 proposes rules but nothing goes live without user action
- Fine-tuning any model — all calibration is prompt-level via few-shot examples and rules

---

## Key files affected (Phase 1)

| File | Change |
|---|---|
| `backend/app/models/` | New `calibration.py` with CalibrationExample, EditorialRule models |
| `backend/app/routers/` | New `calibration.py` router for CRUD endpoints |
| `backend/app/services/prompts.py` | Update `editor_system_prompt()`, add `assemble_writer_context()`, `assemble_evaluation_context()` |
| `backend/app/services/memory_service.py` | Add dual-write methods for calibration data, lookback extraction |
| `backend/app/agents/orchestrator.py` | Wire in context assembly before writer/editor calls |
| `backend/app/agents/editor_personas.py` | **Delete** |
| `backend/app/config/rubrics.py` | **Delete** (after migration to MongoDB) |
| `frontend/src/` | New CalibrationBrowser, RulesManager, InlineScorer components |
| `frontend/src/components/` | Add score-selection toolbar to draft display components |
