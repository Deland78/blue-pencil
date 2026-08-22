# Story Length Types Design Spec

## Summary

Add a story type classification system to Ghost-Writer that drives word count ranges, chapter structure, workflow routing, and agent prompting. The user selects a story type (Flash Fiction, Short Story, Novella, Novel, Trilogy) when creating a project; the system auto-fills length parameters and routes the project through the appropriate generation pipeline.

---

## Story Type Enum & Defaults

New enum `StoryType` with five values:

| Story Type      | Word Count Range   | Default Chapter Length | Default Chapter Count | Has Chapters |
|-----------------|--------------------|------------------------|-----------------------|--------------|
| Flash Fiction   | 100–1,000          | n/a                    | n/a                   | No           |
| Short Story     | 1,000–15,000       | n/a                    | n/a                   | No           |
| Novella         | 20,000–40,000      | 2,500–4,000            | 5–16                  | Yes          |
| Novel           | 60,000–100,000     | 3,000–5,000            | 12–33                 | Yes          |
| Trilogy         | 180,000–300,000    | 3,000–5,000            | 36–100                | Yes          |

---

## Data Model Changes

### Project Model (`backend/app/models/project.py`)

Add to `ProjectBase`:

- `story_type: StoryType` — required, no default. User must select.
- `total_word_count_min: int` — set once at creation from the story type's table. Stored, not computed at read time. Immutable after creation (changes only if `story_type` changes).
- `total_word_count_max: int` — same as above.

Existing chapter fields become `Optional[int]` with no defaults:

- `chapter_count_min: Optional[int] = None`
- `chapter_count_max: Optional[int] = None`
- `chapter_length_min: Optional[int] = None`
- `chapter_length_max: Optional[int] = None`

Remove the existing `ge=` constraints and default values (`8`, `100`, `1000`, `2000`) from these Field definitions. Update the `validate_ranges` root validator to skip validation when chapter fields are `None` (non-chapter story types). For chapter-based types, the validator enforces min ≤ max as before.

### Validation Rules

- `story_type` determines `total_word_count_min/max` — set from the enum's table at creation time, not user-editable.
- For chapter-based types (Novella, Novel, Trilogy): `chapter_count_min * chapter_length_min >= total_word_count_min` and `chapter_count_max * chapter_length_max <= total_word_count_max`. This validation lives as a root validator on `ProjectCreate` (fires on create/update only, not on read-time hydration of `Project` from database).
- For non-chapter types (Flash Fiction, Short Story): all four chapter fields must be `None`. Also enforced on `ProjectCreate`.

### Bidirectional Recalculation Formulas

When the user edits chapter length, chapter count recalculates:

- `chapter_count_min = ceil(total_word_count_min / chapter_length_max)`
- `chapter_count_max = floor(total_word_count_max / chapter_length_min)`

When the user edits chapter count, chapter length recalculates:

- `chapter_length_min = ceil(total_word_count_min / chapter_count_max)`
- `chapter_length_max = floor(total_word_count_max / chapter_count_min)`

Only the last-edited pair triggers recalculation. This logic lives in the frontend (CreateProject form state) and is validated by the backend model.

### Trilogy Chapter Labeling

Add `book_number: Optional[int] = None` to both `ChapterItem` and `OutlineItem` models. For Trilogy projects, `book_number` is required (1, 2, or 3). For all other story types, it must be `None`.

Enforcement: `ChapterItem` and `OutlineItem` are embedded sub-models with no access to the parent project's `story_type`. The `book_number` constraint is enforced via a root validator on the `Project` model (not on the sub-models). The validator cross-references `self.story_type` with all items in `self.outline` and `self.chapters`: if `story_type == trilogy`, every item must have `book_number` in {1, 2, 3}; otherwise, every item must have `book_number == None`.

Display label format: `B{book}-Chap-{num:02d}`. The outline structure groups chapters under books.

Default book split: divide total chapter count into three groups. Remainder chapters go to the last book (e.g., 37 chapters → 12/12/13). The user can customize the split during outline editing.

### Story Type Immutability

`story_type` cannot be changed after outlines or chapters have been generated. The immutability check goes in the update handler in `backend/app/routers/projects.py` (not in the model validator, since it requires querying existing project state). The check: if the incoming `story_type` differs from the stored value AND the project has any outline items or chapter content, return 409 Conflict. If no content exists, `story_type` can be changed freely — and `total_word_count_min/max` is recalculated from the new story type's defaults, and chapter fields are reset to the new type's defaults (or `None` for non-chapter types).

`story_type` is added to `ProjectCreate` (used for both create and update). On update, the router applies the immutability check before persisting.

### Backwards Compatibility / Migration

- Existing projects without `story_type` get `novel` as a read-time default.
- `total_word_count_min/max` for legacy projects: use the Novel story type defaults (60,000–100,000) rather than computing from existing chapter fields. This avoids producing word count ranges that conflict with the Novel story type's defined range.
- Legacy projects are exempt from the cross-validation rule (`count * length` within word count range) at read time — the validation only fires on create/update via `ProjectCreate`, not on hydration from the database. This is naturally the case since the root validator lives on `ProjectCreate`, not on `Project`.
- A backfill script can be run optionally to persist `story_type` and `total_word_count_min/max` on all existing projects.

---

## UI Changes

### CreateProject.tsx

Replace the current four chapter count/length inputs with a story-length section:

1. **Story Type dropdown** — selects from the five types. On change, auto-fills all fields below from the defaults table.
2. **Total Word Count Range** — read-only display (e.g., "60,000–100,000 words"), locked to story type.
3. **Chapter Length Range** — two number inputs (min/max). Only shown for Novella/Novel/Trilogy. When edited, chapter count recalculates using the formulas above.
4. **Chapter Count Range** — two number inputs (min/max). Only shown for Novella/Novel/Trilogy. When edited, chapter length recalculates using the formulas above.

For Trilogy, a note is shown: "Chapters will be organized into 3 books (B1-Chap-01, B2-Chap-01, B3-Chap-01)."

### ProjectInfoTab.tsx

Read-only display. Add:

- Story type as a badge/label at the top.
- Total word count range.
- Chapter count and chapter length ranges (for chapter-based types only).
- For Trilogy, book structure indication.

Editing happens through the existing update endpoint.

### TypeScript Type Changes

Update `Project` interface in `frontend/src/types.ts` to add:

- `story_type: string`
- `total_word_count_min: number`
- `total_word_count_max: number`

Update `createProject` payload in `frontend/src/api.ts` to include `story_type`. The `chapter_count_*` and `chapter_length_*` fields become optional (`number | null`).

---

## Workflow Routing

### Pipeline Paths by Story Type

| Story Type              | Pipeline                                    |
|-------------------------|---------------------------------------------|
| Flash Fiction           | Concept → Single Piece                      |
| Short Story             | Concept → Outline → Single Piece            |
| Novella / Novel / Trilogy | Concept → Outline → Chapter-by-Chapter → Review |

### Single Piece Generation

A new generation mode where the writer agent produces the entire story in one pass. The output is stored as a single chapter (chapter 1) in the existing data model — no new collection or document type needed.

For Short Story, the outline informs the single-piece generation but the story isn't split into separate chapter writes.

#### `write_single_piece()` Specification

New method on the `Orchestrator` class:

```python
def write_single_piece(
    self,
    project_id: str,
    concept: dict,           # the approved concept
    outline: dict | None,    # outline for Short Story, None for Flash Fiction
    story_type: StoryType,
    word_count_min: int,
    word_count_max: int,
) -> dict:
```

Calls the writer agent with `single_piece_draft_prompt()` (see Prompting section). Stores result as chapter 1 with `chapter_number=1`, `book_number=None`.

#### `single_piece_draft_prompt()` Specification

New prompt function in `backend/app/services/prompts.py`:

```python
def single_piece_draft_prompt(
    story_type: StoryType,
    description: str,
    genres: list[str],
    target_audience: str | None,
    concept: dict,
    outline: dict | None,     # None for Flash Fiction
    word_count_min: int,
    word_count_max: int,
    story_bible: dict | None,
) -> str:
```

The prompt includes:
- Story type guidance from `story_type_guidance()`
- Word count target range
- Concept summary
- Outline structure (Short Story only)
- Story bible context (if available)
- Instruction to produce a complete, self-contained piece

### Orchestrator Changes (`backend/app/agents/orchestrator.py`)

The orchestrator checks `project.story_type` to select the pipeline:

- `flash_fiction` → skip outline, call `write_single_piece()`
- `short_story` → generate outline, then call `write_single_piece()` with outline context
- `novella`, `novel`, `trilogy` → existing chapter-by-chapter flow

### Editor/Review Behavior

- Flash/Short Story: editor reviews the single piece holistically (no chapter-level review). Review output (`editorial_recs`, `continuity_feedback`) is stored on the same `ChapterItem` (chapter 1) that holds the single piece content — same fields, same storage path as chapter-level review.
- Novella/Novel/Trilogy: existing chapter-by-chapter review continues.

---

## Agent Prompting

### Story-Type-Specific Guidance

Each story type gets its own prompt block drawn from the story-length prompting guide (source doc since removed; compiled into `backend/app/services/prompts.py`). Guidance is injected into every agent call.

### Implementation

A new function `story_type_guidance(story_type: StoryType) -> str` in `backend/app/services/prompts.py` returns the relevant guidance section. Includes:

- The **structural contract** (e.g., "One crisis, fully inhabited" for Short Story).
- The **length-specific guidance** bullet points.
- The **danger warning** (e.g., "Cleverness over truth" for Flash).
- The **core operation and primary tool** from the progression table.

The guidance text is stored as a Python dict keyed by `StoryType` in the prompts module — compiled from the markdown source.

### Trilogy Prompting

The source guide covers Flash Fiction through Novel but has no Trilogy section. For now, Trilogy reuses Novel guidance verbatim with the following additional framing prepended:

> "This is a trilogy — three books within a single overarching story. Each book should have its own complete dramatic arc while contributing to the trilogy's macro arc. Book 1 establishes the world and central conflict. Book 2 deepens complications and raises stakes. Book 3 resolves the overarching conflict. Apply the Novel guidance below to each individual book."

A dedicated Trilogy section can be added to the guide doc as a future enhancement.

### Prompt Function Changes

Each existing prompt function gains a `story_type: StoryType` parameter:

- `concept_draft_prompt()` — add parameters: `story_type: StoryType`, `word_count_min: int`, `word_count_max: int`. Existing `chapter_count_min`/`chapter_count_max` parameters become `Optional[int] = None`. All other existing parameters (`selected_pitch`, `existing_concept`, etc.) remain unchanged. For chapter-based types, chapter count range is included in the prompt as before. For non-chapter types, word count range is used instead. Prepends `story_type_guidance(story_type)` to the prompt body.
- `outline_prompt()` — add parameter `story_type: StoryType`. All other existing parameters remain unchanged. Prepends `story_type_guidance(story_type)` to the prompt body. For Trilogy, adds an instruction to organize the outline into three books with `B{n}-Chap-{nn}` labeling.
- `chapter_draft_prompt()` — prepends full guidance block. Existing `length_min`/`length_max` parameters continue to work.
- New: `single_piece_draft_prompt()` — see Workflow Routing section above.
- Editor/review prompts — prepend guidance block with the "danger at this length" warning emphasized.

### Concept Model Adaptations for Non-Chapter Types

Changes to `StoryConcept` validators in `backend/app/models/concept.py`:

- Relax `estimated_chapter_count` constraint from `ge=8, le=100` to `ge=1, le=100` to allow non-chapter types to set this to `1`.
- Relax `characters` constraint from `min_length=3, max_length=5` to `min_length=1, max_length=5` to allow Flash Fiction with fewer characters.

For Flash Fiction and Short Story:
- `ConceptItem.estimated_chapter_count` is set to `1` (the single piece).
- `ConceptItem.chapter_breakdown` is repurposed as a structure/scene breakdown for the single piece (list with one entry describing the overall structure). The `ChapterBreakdownItem.chapter_range` field is set to `"1"` for single-piece types. The field name is kept as-is to avoid a schema migration. The concept generation prompt is adjusted to request this format for non-chapter types.

### Injection Points

| Agent Call            | What It Receives                                               |
|-----------------------|----------------------------------------------------------------|
| Concept generation    | Story type, word count range, structural contract              |
| Outline generation    | Full guidance block + chapter count range (if applicable)      |
| Single-piece writing  | Full guidance block + outline (if Short Story) + word count range |
| Chapter writing       | Full guidance block + chapter length range + position context  |
| Editor/review         | Full guidance block + "danger at this length" warning emphasized|

---

## Error Handling

- Backend rejects creates/updates where chapter fields are provided for non-chapter story types.
- Backend rejects creates/updates where `count * length` falls outside the story type's word count range.
- Backend rejects `story_type` changes on projects that have outline or chapter content (409 Conflict).
- Frontend prevents invalid states via locked word count and recalculation logic.
- Frontend hides chapter fields entirely for Flash Fiction and Short Story, preventing user confusion.
- Frontend hides/disables the Outline tab for Flash Fiction projects (no outline step in pipeline). Short Story projects keep the Outline tab since their pipeline includes outline generation.

---

## Testing

- **Unit tests** for `StoryType` defaults table and recalculation formulas (both directions, all five types).
- **Unit tests** for `story_type_guidance()` — each of the five types returns non-empty guidance.
- **Model validation tests** — valid and invalid combinations of `story_type` + chapter fields, including `None` chapter fields for non-chapter types.
- **Model validation tests** — `validate_ranges` skips correctly when chapter fields are `None`.
- **API tests** — create/update project with each story type, verify stored fields.
- **API tests** — reject `story_type` change on project with existing content (409).
- **Orchestrator routing tests** — mock pipeline selection based on `story_type` for all five types.
- **Prompt tests** — `single_piece_draft_prompt()` produces valid prompt for Flash Fiction (no outline) and Short Story (with outline).
- **Frontend** — story type selection triggers correct auto-fill, recalculation works bidirectionally, chapter fields hidden for non-chapter types.
