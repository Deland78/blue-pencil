# Jazz-Driven Concept Pipeline

**Date:** 2026-03-31
**Status:** Draft
**Scope:** Restructure the concept generation pipeline so Jazz Mode is always-on, pitches and concepts emerge from jazz dialogue, the concept data structure is loosened to hold whatever jazz produces, and story type/length awareness prevents the "compressed novel" critique.

---

## Problem Statement

Three issues with the current concept pipeline:

1. **Jazz Mode is optional and disconnected.** It runs only when the user clicks a button. When it does run, the concept draft prompt is self-contained — nothing tells the writer to build on the jazz dialogue. The jazz session is invisible context the model may or may not draw on.

2. **Concept structure is too rigid.** The 4-act `story_arc` (act_1/act_2a/act_2b/act_3), the separate `plot` object (setup/conflict/climax/resolution), the fixed 3-rung stakes ladder with enum levels, and the 3-5 character requirement all force every story into a Hollywood spine. Jazz might develop a circular structure, a single turn, or a five-act descent — the model has to shoehorn it into predetermined slots.

3. **No story-type awareness in writer/editor prompts.** The writer system prompt hardcodes novel-structure expectations ("inciting incident → rising stakes → midpoint shift → climax forces choice"). The editor evaluates against "genre conventions" with no awareness of form. This causes the editor to critique every short story as a compressed novel.

---

## New Pipeline Flow

```
User fills in project form (genre, description, story type, target word count)
    ↓
Jazz Phase 1: Idea Exploration (writer-editor, 1-5 rounds, editor-controlled exit)
    ↓
3 Pitches emerge from jazz dialogue
    ↓
User picks one / regenerates 3 new / rejects all
    ↓
[If reject → user fills in concept fields manually, pipeline ends]
[If pick →]
    ↓
Jazz Phase 2: Pitch Development (writer-editor, 1-5 rounds, editor-controlled exit)
    ↓
Writer drafts structured concept (crystallizes jazz decisions)
    ↓
Editor reviews concept (1 call)
    ↓
Writer revises concept (1 call)
    ↓
Done — validated concept returned to frontend
```

### Key changes from current flow

| Aspect | Current | New |
|---|---|---|
| Jazz activation | Optional button, fixed rounds | Always-on, editor-controlled exit (max 5) |
| Jazz phases | 1 phase (before concept draft) | 2 phases: idea exploration → pitch development |
| Pitch generation | Cold prompt, no jazz context | Pitches emerge from jazz dialogue |
| Concept draft | Self-contained prompt, jazz is invisible context | Prompt explicitly says "crystallize the jazz decisions" |
| Concept calls | 4 (draft → review → revise → final review) | 3 (draft → review → revise) |
| Story type awareness | Not in writer/editor prompts | First-class in jazz, writer, and editor prompts |

---

## Change 1: Always-On Jazz with Flexible Rounds

### Jazz Round Structure

Each jazz phase (idea exploration and pitch development) follows the same loop:

```python
for round_num in range(1, MAX_JAZZ_ROUNDS + 1):  # MAX = 5
    writer_response = provider.chat(writer_prompt, ...)
    editor_response = provider.chat(editor_prompt, ...)
    transcript.append({"round": round_num, "writer": ..., "editor": ...})

    if "[JAZZ_COMPLETE]" in editor_response.content:
        break
```

The editor's response naturally contains critique and direction. The orchestrator checks for the `[JAZZ_COMPLETE]` sentinel at the end. If present, the loop exits. If not, the next round begins. Maximum 5 rounds prevents runaway cost.

### Editor Exit Criteria

The jazz editor's system prompt includes:

> "After each exchange, assess whether the story concept elements are solid and mutually supporting and remaining concerns are minor. If yes, end your response with [JAZZ_COMPLETE]. If not, continue with specific direction for the next round. Do not signal completion if fundamental elements (character motivation, stakes, arc logic, world consistency) are unresolved."

### Story Type Awareness in Jazz

The first writer turn in Jazz Phase 1 receives story type context:

> "You are developing a **{story_type}** ({word_count_min:,}-{word_count_max:,} words) in **{genre}**."

The jazz editor's system prompt includes story-type-calibrated expectations:

- **Flash fiction / Short story:** "This is a short-form work. It needs a single turn or revelation, not a novel's rising-action structure. Do not critique it for lacking subplot complexity, multiple character arcs, or extended world-building. Evaluate whether the core idea can land in the available word count."
- **Novella:** "This is a medium-form work. It supports one main plot thread and 1-2 character arcs. Do not expect the subplot density of a novel."
- **Novel / Trilogy:** "This is a long-form work. Evaluate for subplot potential, multiple character arcs, and sustained narrative engine."

This guidance is constructed from the `StoryType` enum and `STORY_TYPE_DEFAULTS` — no new data needed.

### Removing the Jazz Button

The `jazz_mode` boolean and `jazz_rounds` integer are removed from `GenerateRequest`, `generation_service`, and the orchestrator method signatures. Jazz always runs. The frontend removes the "Deep Explore" toggle. The `jazz_rounds` parameter is replaced by `MAX_JAZZ_ROUNDS = 5` constant in the orchestrator.

---

## Change 2: Jazz Output Drives Downstream Steps

### Pitches Emerge from Jazz

After Jazz Phase 1 completes, the pitches prompt is sent in the **same session** (`--resume`). The prompt opens with:

> "The writer-editor dialogue above explored creative directions for this story. Generate 3 distinct pitches that reflect different approaches discussed. Each pitch should take a meaningfully different direction from the others while building on the ideas explored, not inventing from scratch."

The pitches call shares the jazz session context, so the model has full access to the preceding dialogue.

### Concept Crystallizes from Jazz

After the user picks a pitch and Jazz Phase 2 completes, the concept draft prompt opens with:

> "The writer-editor dialogue above developed the creative direction for the selected pitch. Your job now is to crystallize those decisions into a structured concept. Do NOT start from scratch — the dialogue has already established the approach, characters, tone, arc, and stakes. Capture what was developed."

This replaces the current self-contained concept draft prompt. The structural requirements (JSON schema) remain, but they follow the crystallization instruction rather than preceding it.

### Session Continuity

The entire pipeline runs in a single Claude session:

```
Session created (uuid)
    ├─ Jazz Phase 1 rounds (writer + editor alternating, --session-id then --resume)
    ├─ Pitches call (--resume)
    ├─ [User picks pitch — frontend round-trip, session paused]
    ├─ Jazz Phase 2 rounds (--resume, selected pitch in writer's first prompt)
    ├─ Concept draft call (--resume)
    ├─ Concept review call (--resume)
    └─ Concept revise call (--resume)
```

All calls share one session. The model accumulates context from jazz through to the final revision. This is the existing `--resume` mechanism — no new infrastructure.

---

## Change 3: Loosened Concept Structure

### StoryConcept Model Changes

**New fields:**

| Field | Type | Required | Description |
|---|---|---|---|
| `story_type` | `str` | Yes | One of: flash_fiction, short_story, novella, novel, trilogy |
| `target_word_count` | `Optional[{min: int, max: int}]` | No | Target word count range. Present when user specifies or inferred from story_type defaults. |

**Modified fields:**

| Field | Old | New |
|---|---|---|
| `story_arc` | `StoryArcModel` (act_1/act_2a/act_2b/act_3, each ≥20 chars) | `str` (freeform, ≥50 chars). Contains whatever arc structure jazz developed. |
| `plot` | `Optional[PlotModel]` (setup/conflict/climax/resolution) | **Removed.** Merged into `story_arc`. |
| `stakes_ladder` | `Optional[List[StakesRung]]` with enum levels | `Optional[List[StakesRung]]` where `StakesRung` is `{level: str, description: str}` — freeform level names, no count constraint, description replaces success/failure split. |
| `characters` | `List[CharacterModel]` (min=1, max=5), `key_traits` required (3-5 strings) | `List[CharacterModel]` (min=1, max=10), `key_traits` optional. |
| `estimated_chapter_count` | Required `int` (1-100) | Optional `int` — only present when story type has chapters. |

**Unchanged fields:**

- `concept` (book-jacket summary) — required, the anchor
- `core_concept` (thematic_question, core_promise, central_conflict) — optional but encouraged
- `world_building` — optional container; see genre-aware rules below
- `antagonistic_force_map` — optional string
- `ending_type` — optional string
- `chapter_breakdown` — optional list

### StakesRung Simplification

Current:
```python
class StakesRung(BaseModel):
    level: str  # must be "personal", "societal", or "relational"
    success_consequences: str
    failure_consequences: str
```

New:
```python
class StakesRung(BaseModel):
    level: str  # freeform: "personal", "existential", "moral", whatever jazz surfaced
    description: str  # what's at stake and why it matters
```

The forced success/failure split is reductive. A stake like "Ren's complicity in the gradient's design" doesn't decompose cleanly into success/failure consequences — it's a persistent tension. A single description field holds whatever the jazz dialogue produced.

### Genre-Aware World-Building Rules

The `world_building` field stays optional as a container. But the jazz editor receives genre-aware guidance:

- **Speculative genres** (fantasy, sci-fi, magic realism, alt-history): "This story implies a world that diverges from consensus reality. Before signaling JAZZ_COMPLETE, ensure the writer has established core world rules — how magic/technology/alternate physics works, what the costs and limits are. Without these, the writing model will default to generic genre conventions and drift between chapters."
- **Realist genres** (literary fiction, contemporary, historical, memoir): "World-building rules are unnecessary — the world is the real world. Focus on setting specificity (time, place, social milieu) rather than rule systems."

This means speculative-genre concepts will naturally have `world_building.core_rules` populated because jazz forced the conversation. Realist concepts won't, and that's correct.

### Character Good Bones

The character model keeps the fields that produce good bones: `name`, `role`, `bio`, `goals`, `internal_conflict`. These are the skeleton that supports scene-level depth in drafting.

`key_traits` becomes optional. When jazz produces useful character shorthand ("thinks in chess metaphors", "pathologically honest"), it goes in key_traits. When it doesn't, forcing a list of 3-5 adjectives adds nothing — Opus generates better characterization from bio/goals/internal_conflict than from "stubborn, intelligent, loyal."

The jazz editor's character-development guidance (from SKILLS.md lenses) pushes on the elements that matter for good bones: Want vs Need, the wound that created the gap, and the behavioral signal that encodes the character's inner state. These produce a psychology Opus can reason from during drafting.

### Migration Path

Existing concepts in MongoDB with the old `story_arc` object format need to be readable. The concept validator accepts both formats:

- **Old format** (`{act_1, act_2a, act_2b, act_3}`): Concatenate into a single string on read: `f"Act 1: {act_1}\nAct 2a: {act_2a}\nAct 2b: {act_2b}\nAct 3: {act_3}"`
- **New format** (string): Use as-is.

No database migration needed — normalization happens at validation time.

The removed `plot` field: existing concepts that have `plot` data don't lose it — it stays in the MongoDB document. It's just no longer part of the validated model. If needed downstream, it can be read directly from the document.

---

## Writer and Editor Prompt Changes

### Writer System Prompt

Current line 242 hardcodes novel structure:
> "Structure: inciting incident -> rising stakes -> midpoint shift -> climax forces choice"

Replace with story-type-aware guidance. The writer system prompt becomes a function that takes `story_type`:

- **Flash fiction / Short story:** "Structure: a single turn, revelation, or emotional shift. The story needs one movement, not an escalating sequence."
- **Novella:** "Structure: one main arc with room for a secondary thread. Midpoint shift optional but effective."
- **Novel / Trilogy:** "Structure: inciting incident → rising stakes → midpoint shift → climax forces choice. Multiple threads can interweave."

### Editor System Prompt for Jazz

The jazz editor needs different guidance than the prose-evaluation editor. It's a developmental editor, not a line editor. Its prompt emphasizes:

1. Story type and word count constraints (see above)
2. Whether concept elements are mutually supporting
3. Character good-bones checks (Want/Need/Wound, psychological coherence)
4. Genre-appropriate world rules (speculative genres only)
5. Arc logic for the chosen story type
6. The `[JAZZ_COMPLETE]` exit signal with criteria

### Concept Draft Prompt

The JSON schema in the concept draft prompt is updated to match the new model:
- `story_arc` becomes a single string field
- `plot` is removed
- `stakes_ladder` uses the simplified schema
- `key_traits` is listed as optional
- `story_type` and `target_word_count` are added
- `estimated_chapter_count` is conditional on `has_chapters`

---

## API and Frontend Changes

### Backend API

The `GenerateRequest` model changes:

- Remove: `jazz_mode`, `jazz_rounds`
- Keep: `story_type`, `genre`, `target_audience`
- Add: `target_word_count` (optional, inferred from story_type defaults if not provided)

The pitch generation endpoint returns include `jazz_transcript` from Phase 1.

The concept generation endpoint receives the `selected_pitch` and returns `jazz_transcript` from Phase 2.

A new flow replaces the current single-endpoint design:

1. `POST /{project_id}/generate-pitches` — runs Jazz Phase 1 + pitch generation. Returns `{pitches: [...], jazz_transcript: [...], session_id: str}`.
2. `POST /{project_id}/generate-concept` — receives `selected_pitch` and `session_id` (to resume). Runs Jazz Phase 2 + concept draft + review + revise. Returns concept + jazz transcript.

The `session_id` is returned from the pitches call so the concept call can resume the same session. If the user regenerates pitches, a new session starts.

### Frontend

- Remove "Deep Explore" toggle from OverviewTab
- Jazz transcript display remains (collapsible dialogue view) — now always present
- Pitch selection UI unchanged
- "Reject all" option leads to manual concept editing (existing functionality)

---

## Cost and Latency Impact

### Per-concept generation

| Stage | Current (no jazz) | Current (with jazz, 3 rounds) | New |
|---|---|---|---|
| Jazz Phase 1 | — | 6 calls (3 rounds × 2) | 2-10 calls (1-5 rounds × 2) |
| Pitches | 1 call | 1 call | 1 call (in session) |
| Jazz Phase 2 | — | — | 2-10 calls (1-5 rounds × 2) |
| Concept draft | 1 call (Opus) | 1 call (Opus) | 1 call (Opus) |
| Concept review | 1 call (Opus) | 1 call (Opus) | 1 call (Sonnet) |
| Concept revise | 1 call (Sonnet) | 1 call (Sonnet) | 1 call (Sonnet) |
| Concept final review | 1 call (Sonnet) | 1 call (Sonnet) | — (removed) |
| **Total** | **4 calls** | **10 calls** | **7-23 calls** |

The typical case will be 2-3 rounds per jazz phase (editor exits early when concepts gel), so ~11-15 calls. The removed final review partially offsets the always-on jazz cost.

**Token accumulation note:** Because the pipeline runs in a single session with `--resume`, each subsequent call includes the full conversation history as input tokens. By the concept revision call, accumulated input includes all jazz rounds, pitches, jazz phase 2, concept draft, and concept review — roughly 15,000-25,000 tokens. The Opus concept draft call (which now has jazz context preceding it) is the most expensive single call. Realistic total pipeline cost: **$0.50-1.00 per concept generation** with jazz, vs $0.30-0.50 without. This is acceptable for the quality improvement jazz provides.

---

## Resilience and Edge Cases

### Session Continuity Across HTTP Round-Trip

The pipeline spans two HTTP requests (pitches → user picks → concept). The session_id must survive the gap. Risks:

1. **Session expiry:** Claude CLI sessions may be garbage-collected during the delay between user pitch selection and concept generation.
2. **Retry logic destroys session_id:** The `ClaudeCliProvider` retry logic (line 285-297) generates a fresh UUID on retry, orphaning the session context.

**Mitigations:**

- **Persist jazz transcripts to MongoDB.** After Jazz Phase 1 completes, save the transcript to the project document. This is the durable artifact — the session is a convenience, not a requirement.
- **Graceful session fallback.** When `POST /generate-concept` tries to `--resume` the session and fails (expired, not found), start a fresh session with the Jazz Phase 1 transcript + selected pitch injected as a prompt preamble. The concept call loses conversational continuity but retains all creative decisions.
- **Capture actual session_id from responses.** The orchestrator must read `response.session_id` from each CLI call and use it for subsequent `--resume` calls, rather than relying on the UUID it generated at the start. This prevents the retry-replaces-session-id bug.
- **Invalidate session_id on reject-all.** If the user rejects all pitches, the frontend discards the session_id. Regenerating pitches starts a fresh session.

### Jazz Exit Sentinel Robustness

The `[JAZZ_COMPLETE]` sentinel check:

- **Case-insensitive regex:** Match `r'(?i)\[jazz[_\s]?complete\]'` instead of exact substring.
- **Minimum 2 rounds:** The sentinel is only honored starting from round 2. This prevents premature exit if the model hallucinates it in round 1.
- **Jazz prompts must NOT include JSON-only constraint.** The jazz writer and editor use natural prose system prompts (`jazz_writer_system_prompt()` and `jazz_editor_system_prompt()`), not the JSON-constrained `writer_system_prompt()`. After jazz completes, structured calls switch to JSON-constrained prompts. The `--resume` mechanism supports changing system prompts between calls.

### Concept Validator Sync

The concept validator's repair prompt (`_repair_concept()` in `concept_validator.py`) hardcodes the old schema. It must be fully rewritten to match the new model:
- `story_arc` as a string, not an object
- No `plot` field
- Simplified `StakesRung` (level + description)
- `key_traits` optional
- `estimated_chapter_count` optional
- `story_type` and `target_word_count` added

Consider generating the repair prompt's schema section from `StoryConcept.model_json_schema()` to keep them in sync automatically.

The `_unwrap_nested_json()` heuristics must also be updated — they currently check for `estimated_chapter_count` as a required field indicator.

### Story Arc Migration at Read Boundary

Old concepts in MongoDB have `story_arc` as an object (`{act_1, act_2a, act_2b, act_3}`). Normalization happens at the **read boundary** — when loading a concept from MongoDB, not at validation time:

```python
def normalize_story_arc(story_arc):
    if isinstance(story_arc, dict):
        parts = [f"{k.replace('_', ' ').title()}: {v}" for k, v in story_arc.items() if v]
        return "\n".join(parts)
    return story_arc  # already a string
```

Applied everywhere concepts are loaded (generation_service, outline generation, chapter drafting).

The removed `plot` field stays in MongoDB documents — it's just no longer part of the validated model. No database migration needed.

### Chapter Count Fallback

When `estimated_chapter_count` is absent (short stories, flash fiction), downstream outline generation derives it from `STORY_TYPE_DEFAULTS[story_type]` (`chapter_count_min` / `chapter_count_max`). For story types with `has_chapters: False`, outline generation is skipped entirely.

### Original Drafts Field List

The `_extract_original_drafts` function in `orchestrator.py` updates its preserved fields list: remove `plot`, keep `story_arc` (now a string), keep `characters` and `world_building`.

### Outline and Chapter Jazz Removal

The `jazz_mode` and `jazz_rounds` parameters are removed from outline generation and chapter writing endpoints as well — jazz is concept-phase only. These workflows retain their existing parallel dimension evaluation + revision cycle. The `_run_jazz_dialogue` method itself stays in the codebase (used by the concept pipeline's new always-on jazz) but is no longer exposed as an optional parameter on other workflows.

---

## Files to Modify

| File | Changes |
|---|---|
| `backend/app/models/concept.py` | Loosen StoryConcept: story_arc → string, remove PlotModel, simplify StakesRung, add story_type/target_word_count, key_traits optional, estimated_chapter_count optional |
| `backend/app/services/prompts.py` | Add `jazz_writer_system_prompt()`, `jazz_editor_system_prompt(story_type, genre)` (no JSON constraint). Make `writer_system_prompt(story_type)` story-type-aware. Update `concept_draft_prompt` with crystallization instruction. Update `concept_pitches_prompt` to reference jazz context. Remove `concept_final_review_prompt` usage. |
| `backend/app/agents/orchestrator.py` | Two-phase jazz loop with editor-controlled exit (min 2 rounds, max 5, sentinel regex). Remove jazz_mode/jazz_rounds params from all methods. Persist jazz transcript to MongoDB after Phase 1. Capture response.session_id for resumed calls. Session fallback on resume failure. Update `_extract_original_drafts` field list (remove plot). 3-call concept (remove final review). |
| `backend/app/services/generation_service.py` | Remove jazz_mode/jazz_rounds pass-through. Update generate_concept/generate_pitches signatures. Add `normalize_story_arc()` utility, apply at concept read boundary. |
| `backend/app/routers/agents.py` | Remove jazz_mode/jazz_rounds from GenerateRequest (pitches, concept, outline, chapter endpoints). Add target_word_count. Return session_id from pitches endpoint. |
| `backend/app/services/concept_validator.py` | Full rewrite of `_repair_concept()` prompt to match new schema (consider auto-generating from `StoryConcept.model_json_schema()`). Update `_unwrap_nested_json()` heuristics. Accept both old story_arc object and new string. Relax validation constraints. |
| `backend/app/models/story_types.py` | No changes — existing StoryType enum and defaults are sufficient |
| `backend/tests/unit/test_orchestrator_cli.py` | Update concept/pitch tests for two-phase jazz + 3-call concept. Update jazz mode tests for always-on + editor-controlled exit. |
| `backend/tests/unit/test_dimension_prompts.py` | Add tests for story-type-aware prompts |
| `backend/tests/unit/test_concept_validator.py` | Test old-format story_arc migration, new schema validation |
| Frontend: `OverviewTab` | Remove Deep Explore toggle, jazz transcript always displayed |
