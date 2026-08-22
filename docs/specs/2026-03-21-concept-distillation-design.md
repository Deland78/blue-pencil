# Concept Distillation & Scoped Review

## Problem

The Story Concept tab accumulates detail that belongs in later phases (outlining, scene drafting). When the editor reviews, it critiques detail-level issues that don't impact the concept, inflating the areas-for-improvement list and deflating the rating. Strong detail shouldn't be discarded — it should carry forward to the phase where it matters.

## Solution

Build distillation into the 4-call concept generation workflow. The editor (Call 2) separates concept-level content from phase-specific detail, reviews only the concept-level content, and stages the detail for later retrieval via Hindsight. The user curates what carries forward before acceptance.

## Design

### Data Model

One new field on `ConceptItem`:

```python
original_drafts: Optional[dict] = None
```

Structure after Call 2:

```json
{
  "characters": [
    {
      "name": "Marcus",
      "details": [
        { "content": "His betrayal triggers the Act 2b reversal", "phases": ["outlining"] },
        { "content": "Taps his ring finger when lying", "phases": ["scene_drafting"] },
        { "content": "Former mentor to protagonist, now rival", "phases": ["outlining", "scene_drafting"] }
      ]
    }
  ],
  "story_arc": [
    { "content": "Act 2a ends with the false victory at the summit", "phases": ["outlining"] }
  ],
  "world_building": [
    { "content": "Magic requires blood-price — each spell shortens the caster's life", "phases": ["outlining", "scene_drafting"] },
    { "content": "Commoners spit left when passing a mage", "phases": ["scene_drafting"] }
  ],
  "plot": [
    { "content": "Climax hinges on protagonist choosing between two allies", "phases": ["outlining"] }
  ]
}
```

Each detail entry is tagged with the phase(s) where it should resurface. The editor (Call 2) determines the tagging per detail, not per field. Valid phases: `outlining`, `scene_drafting`.

**Note:** `characters` uses a nested structure `[{name, details: [{content, phases}]}]` because details are entity-scoped. Other fields (`world_building`, `story_arc`, `plot`) use a flat `[{content, phases}]` array. The frontend handles both shapes.

### Fields Distilled vs. Untouched

**Distilled** (detail-heavy, targeted by Call 2):
- `characters` — bios, backstory, mannerisms
- `world_building` — granular rules, culture, power structures
- `story_arc` — scene-level detail within acts
- `plot` — granular setup/conflict/climax/resolution

**Untouched** (already concept-level):
- `concept` (book-jacket text)
- `core_concept` (thematic question, core promise, central conflict)
- `ending_type`
- `antagonistic_force_map`
- `stakes_ladder`

**Excluded from distillation:** `chapter_breakdown` — intentionally omitted. Chapter breakdowns are an outlining artifact that will be rebuilt from scratch during the outline phase. They don't carry forward as detail.

### Distilled Field Schema

Distilled fields use the **same schema** as existing concept fields — same shape, terser content. For example, a distilled `characters` entry is still `{name, role, bio, goals, key_traits, internal_conflict}` but with concept-level summaries instead of scene-level detail. This means `distilled` values map directly onto existing concept fields with no schema changes.

### 4-Call Workflow Changes

**Call 1 (Opus — Writer drafts):** No change. Produces rich, detailed concept.

**Call 2 (Opus — Editor distills + reviews):** New two-part task:
1. For each detail-heavy field, produce a concept-level summary using the same field schema. Keep critical details central to the story concept (e.g., the Ring in Lord of the Rings). Extract remaining detail as discrete entries tagged by phase.
2. Review the distilled concept on the existing 6 criteria.

Output schema:

```json
{
  "distilled": {
    "characters": [...],
    "world_building": {...},
    "story_arc": {...},
    "plot": {...}
  },
  "original_drafts": {
    "characters": [
      {
        "name": "Character Name",
        "details": [
          { "content": "...", "phases": ["outlining"] },
          { "content": "...", "phases": ["scene_drafting"] }
        ]
      }
    ],
    "world_building": [
      { "content": "...", "phases": ["outlining", "scene_drafting"] }
    ],
    "story_arc": [
      { "content": "...", "phases": ["outlining"] }
    ],
    "plot": [
      { "content": "...", "phases": ["outlining"] }
    ]
  },
  "review": {
    "overall_rating": 8,
    "summary": "...",
    "strengths": [...],
    "issues": [...],
    "per_criterion_scores": {...},
    "recommend_rewrite": false,
    "rewrite_priorities": [...]
  }
}
```

**Parsing change:** The existing `parse_concept_review()` expects a `ConceptReview` JSON directly. With the new wrapper, the orchestrator must extract `output["review"]` before passing to the parser, and handle `output["distilled"]` and `output["original_drafts"]` separately.

**Fallback:** If Call 2 produces a valid review but fails to include `distilled` or `original_drafts`, proceed with the un-distilled concept fields from Call 1. Set `original_drafts = None`. The workflow continues without distillation — no error, just no separation.

**Call 3 (Sonnet — Writer revises):** Receives both the distilled concept and original drafts explicitly via a new `original_drafts` parameter on `concept_revise_prompt()`. Instructed to revise the distilled version only, using originals as reference to preserve the spirit of the author's intent. Does not rely on session context for original_drafts.

**Call 4 (Sonnet — Editor final review):** Reviews the revised distilled concept. No change to review prompt.

### Request Review Flow

No distillation. Reviews the concept as-is. This is unchanged from current behavior — by the time the user is editing, content is already at concept level from the first pass.

### Acceptance Flow

On Accept:
1. Iterate remaining entries in `original_drafts`
2. Persist each detail to both:
   - **Hindsight** — indexed with phase tags as metadata for semantic retrieval
   - **`project.story_bible`** — as `StoryBibleItem` documents with appropriate `type` and `source`, consistent with existing approval pattern
3. Set `original_drafts` to `None` on the concept document

**Retrieval note:** Hindsight's `reflect()` and `recall()` are semantic — they do not filter by phase tags. Phase tags are stored as metadata for future post-filtering but v1 relies on semantic relevance for retrieval. This is acceptable because the detail content itself is contextually relevant to the right phase (e.g., "Taps his ring finger when lying" will semantically match scene-drafting queries, not outline-structure queries).

### Frontend Changes

**Detail-heavy fields get:**
- Expand/collapse toggle — only visible when `original_drafts` has content for that field
- Expanded view shows original detail entries as read-only styled blocks
- Delete icon (trash) on each detail entry — always available, no Edit Mode required
- Delete removes the detail from `original_drafts` via the existing concept update endpoint — extend `ConceptUpdateRequest` with `original_drafts: Optional[dict] = None`, frontend sends the full `original_drafts` dict with the deleted entry removed

**After acceptance:** Expand buttons disappear (`original_drafts` is cleared).

**Migration:** Existing concepts have no `original_drafts` field. The `Optional[dict] = None` default handles this — frontend treats `null`/`undefined` identically (no expand toggle shown).

**No changes to:** ConceptReview display, ContentActionBar, Request Review flow, Edit Mode behavior.
