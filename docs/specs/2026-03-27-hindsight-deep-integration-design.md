# Hindsight Deep Integration: Mental Models, Directives & Gap Closure

**Date:** 2026-03-27
**Status:** Reviewed
**Depends on:** 2026-03-18-hindsight-memory-replacement-design.md, 2026-03-25-taste-calibrated-harness-design.md

## Problem

Ghost Writer uses Hindsight as a semantic memory layer but only exercises ~30% of its capabilities. The current integration uses `retain()`, `reflect()`, `list_memories()`, and `delete_bank()`. Major features — Mental Models, Directives, bank configuration, entity graphs, temporal reasoning, `recall()` with tag filtering, and `retain_batch()` — are unused.

Meanwhile, five MongoDB registry collections (foreshadowing, entity_registry, character_moments, rolling_summaries, editorial_notes) maintain story continuity state. Context is assembled into prompts by hand-coded formatting logic in `context_assembly.py` and `memory_service.py`. This is brittle, doesn't benefit from Hindsight's multi-strategy retrieval or LLM synthesis, and requires manual maintenance as the data model evolves.

Editorial rules live in MongoDB and are fetched/formatted by `context_assembly.py` at prompt assembly time. They're invisible to Hindsight — meaning `reflect()` calls and Mental Model refreshes don't know about them.

## Decision: Layer, Don't Replace

MongoDB remains the structured CRUD source of truth for all registry data and editorial rules. Hindsight becomes the intelligent synthesis layer on top — Mental Models auto-synthesize context from retained memories, and Directives enforce editorial rules at the memory layer.

The write path stays the same: `_ingest_continuity_facts()` writes to MongoDB registries AND retains to Hindsight. The read path changes: instead of hand-formatting MongoDB queries into prompt text, consumers call `get_mental_model()` for pre-synthesized, consumer-oriented context.

## Architecture

### Mental Models (3 per project)

Each project bank (`bank_id = project_id`) gets three Mental Models, created lazily on first chapter generation.

#### `continuity-state`

The authoritative world model. Synthesizes all retained continuity facts into a structured world state.

- **source_query**: "What is the current state of the story world? Include: all named characters with their current emotional state, relationships, knowledge, and location; the timeline of major events in chronological order; all open plot threads and foreshadowing elements with where they were planted and their intended resolution; any world rules or constraints established so far."
- **trigger**: `{"refresh_after_consolidation": true}`
- **tags**: `["continuity"]`
- **max_tokens**: 4096
- **Consumers**: UI display ("story world state" view), writer-context, editor-context

#### `writer-context`

Creative fuel for the writer agent. Shapes continuity data as inspiration and guidance.

- **source_query**: "What does a writer need to know before drafting the next scene? Synthesize: character arcs and emotional trajectories to maintain; open foreshadowing threads that could be advanced or resolved; the current narrative momentum and tone; any positive editorial guidance about what's working well. Frame everything as creative fuel — what to build on, what to protect, what opportunities exist."
- **trigger**: `{"refresh_after_consolidation": true}`
- **tags**: `["continuity", "editorial_positive"]`
- **max_tokens**: 3072
- **Consumers**: orchestrator outline/chapter generation (replaces `build_legacy_context_pack()`)

#### `editor-context`

Verification checklist for the editor agent. Shapes continuity data as things to check.

- **source_query**: "What should an editor verify when reviewing a draft? Synthesize: established character behaviors and knowledge that assertions should be checked against; timeline facts that could be contradicted; open foreshadowing that must not be accidentally resolved or forgotten; entity states (locations, relationships) that must remain consistent. Frame everything as a verification checklist — what to look for, what to flag."
- **trigger**: `{"refresh_after_consolidation": true}`
- **tags**: `["continuity", "editorial_all"]`
- **max_tokens**: 3072
- **Consumers**: `context_assembly.py` for evaluators, lookback verification (replaces `_build_continuity_brief()`)

#### Lifecycle

- **Creation**: Lazy — created on first `ensure_mental_models(project_id)` call, which is invoked before the first chapter generation. Not created at project creation time (no content to synthesize yet). Uses deterministic IDs (`continuity-state`, `writer-context`, `editor-context`) so `create_mental_model()` calls are idempotent — if the model already exists (e.g., concurrent calls), creation is a no-op.
- **Refresh**: Automatic via `refresh_after_consolidation` trigger. When new content is retained to the bank (chapter text, continuity facts, editorial notes), Hindsight consolidates observations and triggers Mental Model refresh.
- **Manual refresh**: Available via API endpoint `POST /projects/{id}/memory/refresh-models` for debugging and UI use.
- **Deletion**: Cascade with `delete_bank()` on project deletion.
- **Empty content handling**: `create_mental_model()` triggers background synthesis. If `get_mental_model()` is called before synthesis completes, content may be empty. `get_writer_context()` / `get_editor_context()` / `get_continuity_state()` check for empty/None content and fall back to the legacy context assembly path (`build_legacy_context_pack()` / `_build_continuity_brief()`). This means the first generation for a new project may use legacy context, which is acceptable — subsequent generations use Mental Models.
- **Timeout**: Mental Model reads use a 10-second timeout (not the client default of 300s) to avoid blocking the generation pipeline. On timeout, fall back to legacy context.

### Directives (Editorial Rules at the Memory Layer)

Editorial rules synced from MongoDB to Hindsight Directives. This means any `reflect()` call or Mental Model refresh automatically respects the rules without application-layer assembly.

#### Sync: MongoDB → Hindsight (one-way push)

| EditorialRule (MongoDB) | Directive (Hindsight) |
|---|---|
| `rule_text` | `content` |
| `dimension` + `rule_type` | `name`: e.g. "[CRAFT] [deduction] Drop 2 points when..." |
| `active` | `is_active` |
| `scope.level` | `tags`: `["scope:universal", "dim:craft"]` |
| `penalty_points` | Included in `content` text for deduction rules |

#### Scope → Bank Mapping

| Rule Scope | Hindsight Bank | Rationale |
|---|---|---|
| `universal` | Project bank (all projects get these) | Simplest — sync universal rules to every project bank on creation. Alternative (shared bank) would require cross-bank reflect which Hindsight doesn't support. |
| `genre` | Project bank (filtered by project genre) | Same — sync genre-matching rules to project bank at creation and when genre changes. |
| `project` | Project bank (`project_id`) | Direct mapping. |
| `chapter` | Project bank, tagged `chapter:{n}` | Tag-filtered. Mental Models with chapter-scoped tags pick these up contextually. |

Note: Universal and genre rules are copied to each project bank rather than maintained in shared banks, because Hindsight `reflect()` and Mental Models operate within a single bank. A reconciliation function re-syncs all applicable rules to a project bank on demand.

#### Priority Mapping

| Rule Type | Directive Priority | Rationale |
|---|---|---|
| `deduction` | 10 | Penalties are hard constraints — injected first |
| `lookback_trigger` | 5 | Verification instructions — mid-priority |
| `positive_guidance` | 1 | Aspirational guidance — lowest priority |

#### Sync Hooks

CRUD operations on `EditorialRule` trigger corresponding Directive operations:

- `create_editorial_rule()` → `create_directive()` on applicable bank(s)
- `update_editorial_rule()` → `update_directive()`
- Toggle active/inactive → `update_directive(is_active=...)`
- `delete_editorial_rule()` → `delete_directive()`

All sync operations are non-blocking (log warning on failure). A `reconcile_directives(project_id)` function re-syncs all applicable rules for a project, callable from API for recovery.

#### Directive Identity Mapping

Each synced Directive uses a deterministic name: `"rule:{mongo_rule_id}"`. This allows lookup by name without storing a mapping dict. On update/delete, the code calls `list_directives(bank_id)`, finds the Directive with the matching name, and operates on its `directive_id`.

#### Reconciliation Strategy

`reconcile_directives(project_id)` is a full-replace operation:
1. `list_directives(bank_id)` → delete all existing Directives in the bank
2. Query MongoDB for all applicable rules (universal + genre-matching + project-scoped + chapter-scoped)
3. `create_directive()` for each rule

This avoids complex diffing and handles all edge cases (orphaned directives, stale mappings, missing syncs).

#### Universal/Genre Rule Fan-Out

When a universal or genre-scoped rule is created/updated/deleted, all affected project banks need re-syncing. This fan-out runs asynchronously:
- The CRUD endpoint returns immediately after the MongoDB write
- A background task enumerates affected projects and calls `reconcile_directives()` for each
- For genre rules, only projects with matching genre are affected
- Current scale assumption: <50 projects per user. If this grows, fan-out should move to a task queue

### Bank Configuration

Currently, project banks use server defaults. This design adds per-bank configuration:

- **`reflect_mission`**: Set to project genre + concept summary. E.g. "You are the memory system for a dark fantasy novel about a fallen paladin seeking redemption. Maintain story continuity and editorial standards."
- **`retain_mission`**: "Extract characters, locations, plot events, foreshadowing elements, and emotional beats. Track entity state changes and timeline progression."
- **`retain_extraction_mode`**: `"verbose"` (story content is nuanced — prefer over-extraction to under-extraction)
- **`enable_observations`**: `true` (auto-consolidate observations, which feed Mental Model triggers)
- **`observations_mission`**: "Consolidate story continuity facts. When multiple memories reference the same character, location, or plot thread, synthesize them into a single authoritative observation tracking the latest state."

Bank configuration is set at `ensure_mental_models()` time and updated when the project's genre or concept changes.

### Retain Path Improvements

#### retain_batch()

Replace the per-item `retain()` loop in `index_items()` with `retain_batch()`:

```python
# Before (current):
for item in items:
    _client.retain(bank_id=project_id, content=item["content"], tags=tags)

# After:
batch_items = [{"content": item["content"], "tags": _build_tags(item)} for item in items]
_client.retain_batch(bank_id=project_id, items=batch_items, retain_async=True)
```

`retain_async=True` means the HTTP call returns immediately and Hindsight processes in the background. This is safe because story bible indexing is fire-and-forget — the data is already in MongoDB.

#### Tag-Filtered Recall

The current `recall()` wrapper accepts filter parameters but ignores them. Fix by passing tags:

```python
def query_relevant_facts(self, project_id, query, type_filter=None, importance_filter=None):
    tags = []
    if type_filter:
        tags.append(type_filter)
    if importance_filter:
        tags.append(f"importance:{importance_filter}")
    resp = _client.recall(bank_id=project_id, query=query, tags=tags, tags_match="any_strict")
    return [{"content": r.text, "id": r.id} for r in resp.results]
```

#### Semantic Calibration Recall

Wire `recall_calibration()` into `context_assembly.py` to fetch semantically similar calibration examples instead of the current unranked `list_calibration_examples()`.

Note: Hindsight's `recall()` API controls result volume via `max_tokens`, not a result count parameter. The existing `recall_calibration()` method incorrectly passes `n_results` which is silently ignored. Fix: use `max_tokens` to control volume, then truncate the result list client-side.

```python
# In context_assembly.py, replace:
examples = calibration_service.list_calibration_examples(dimension=dim, limit=5)

# With:
examples = memory_service.recall_calibration(
    query=f"Score this passage on {dim}: {draft_excerpt[:500]}",
    tags=[f"dim:{dim}"],
    max_tokens=2048  # ~5 examples worth of content
)
# Truncate to 5 results client-side
examples = examples[:5]
```

In `memory_service.py`, fix `recall_calibration()` to use `max_tokens` instead of `n_results`:

```python
def recall_calibration(self, query, tags=None, max_tokens=2048):
    resp = _client.recall(
        bank_id=self._CALIBRATION_BANK,
        query=query,
        tags=tags,
        tags_match="any_strict",
        max_tokens=max_tokens,
    )
    return [{"content": r.text, "id": r.id, "tags": r.tags} for r in resp.results]
```

### Bug Fix: Lookback reflect() Call

`lookback_service.py` line 215 appears to call `client.reflect()` with positional args instead of keyword args. Fix:

```python
# Before (potential bug):
resp = client.reflect(reflect_query, REFLECT_ANALYSIS_SCHEMA)

# After:
resp = client.reflect(
    bank_id=_CALIBRATION_BANK,
    query=reflect_query,
    response_schema=REFLECT_ANALYSIS_SCHEMA
)
```

Confirmed bug: `reflect()` signature is `reflect(self, bank_id, query, ...)`. The current code passes `reflect_query` as `bank_id` and `REFLECT_ANALYSIS_SCHEMA` as `query`.

## Code Changes Summary

### Files Modified

| File | Change |
|---|---|
| `memory_service.py` | Add `ensure_mental_models()`, `get_writer_context()`, `get_editor_context()`, `get_continuity_state()`, `refresh_mental_models()`, `reconcile_directives()`. Replace `index_items()` loop with `retain_batch()`. Fix `query_relevant_facts()` tag filtering. Fix `recall_calibration()` to use `max_tokens` instead of `n_results`. |
| `context_assembly.py` | Replace `_build_continuity_brief()` body with `get_mental_model()` call (affects all 3 callers: `assemble_writer_context()`, `assemble_evaluation_context()`, `assemble_dimension_context()`). Replace `list_calibration_examples()` with `recall_calibration()`. Remove hand-formatting logic. |
| `calibration_service.py` | Add Directive sync hooks to `create_editorial_rule()`, `update_editorial_rule()`, toggle, delete. Add `reconcile_directives()`. Background fan-out for universal/genre rule changes. |
| `lookback_service.py` | Fix `reflect()` call signature (confirmed bug — positional args in wrong order). Import `_CALIBRATION_BANK` from memory_service constants. |
| `orchestrator.py` | Replace `build_outline_context()` / `build_chapter_context()` calls with `get_writer_context()`. Call `ensure_mental_models()` before first generation. |
| `approval_service.py` | Call `ensure_mental_models()` after first chapter approval if not already created. |
| `routers/projects.py` | Add new endpoints: `POST /memory/refresh-models`, `GET /memory/models`, `POST /memory/reconcile-directives`. Extend `GET /memory/stats`. |
| `config.py` | No changes needed (existing `HINDSIGHT_BASE_URL` sufficient). |

### Files Added

| File | Purpose |
|---|---|
| `services/hindsight_models.py` | Constants for Mental Model names, source_queries, bank config defaults. Keeps magic strings out of memory_service. |

### Router / API Changes

| Endpoint | Change |
|---|---|
| `POST /projects/{id}/memory/refresh-models` | New — triggers manual Mental Model refresh |
| `GET /projects/{id}/memory/models` | New — returns current Mental Model content (for UI "world state" view) |
| `POST /projects/{id}/memory/reconcile-directives` | New — re-syncs all editorial rules as Directives |
| `GET /projects/{id}/memory/stats` | Extend — include Mental Model count and last_refreshed timestamps |

### Migration

No data migration needed. Mental Models are created lazily and populated from existing retained memories. Directives are synced on first `reconcile_directives()` call. Existing MongoDB data is untouched.

For existing projects with retained Hindsight data: calling `ensure_mental_models()` creates the Mental Models which immediately synthesize from existing bank content. For projects without Hindsight data: `_ensure_indexed()` (existing lazy reindex) populates the bank from MongoDB story_bible, then Mental Models are created.

## Testing Strategy

### Unit Tests

- `test_mental_models.py`: Mental Model creation, lazy initialization, refresh, deletion, content retrieval. Mock Hindsight client.
- `test_directives_sync.py`: Rule CRUD → Directive sync (create, update, toggle, delete). Scope→bank mapping. Priority mapping. Reconciliation. Mock Hindsight client.
- `test_context_assembly_models.py`: Context assembly using Mental Model content instead of hand-formatting. Fallback when Mental Model unavailable.
- `test_retain_batch.py`: Batch retention replaces per-item loop. Async flag. Error handling.
- `test_recall_filtered.py`: Tag-filtered recall. Semantic calibration recall.

### Integration Tests (require live Hindsight)

- Create bank → retain content → verify Mental Models created and contain expected synthesis
- Create editorial rules → verify Directives synced → verify reflect output respects rules
- Full generation flow: retain story bible → ensure models → get writer context → verify context includes key facts
- Reconciliation: manually corrupt Directives → reconcile → verify restored

### Fallback Tests

- Hindsight unavailable → Mental Model calls return empty string → orchestrator falls back to existing behavior
- Mental Model not yet created → `get_writer_context()` returns empty → orchestrator uses full story_bible
- Mental Model created but content empty (synthesis not yet complete) → same fallback to legacy context
- Mental Model read times out (>10s) → falls back to legacy context
- Directive sync fails → editorial rule still saved to MongoDB → context_assembly falls back to MongoDB query
- Concurrent `ensure_mental_models()` calls → idempotent (deterministic IDs), no duplicate creation
- Directive priority mapping → deduction=10, lookback_trigger=5, positive_guidance=1 verified in tests
- `recall()` with `max_tokens` → result list truncated client-side to expected count

## Phases

### Phase 1: Mental Models + Bank Config (core value)
- `hindsight_models.py` constants
- `ensure_mental_models()` in memory_service
- `get_writer_context()`, `get_editor_context()`, `get_continuity_state()`
- Bank configuration (reflect_mission, retain_mission, observations)
- Wire into orchestrator (replace `build_legacy_context_pack`)
- Wire into context_assembly (replace `_build_continuity_brief`)
- Router endpoints for refresh and model content
- Unit + integration tests

### Phase 2: Directives Sync
- Directive sync hooks in calibration_service
- Scope→bank mapping logic
- `reconcile_directives()` function
- Wire universal/genre rules to project banks on creation
- Router endpoint for reconciliation
- Unit + integration tests

### Phase 3: Retain/Recall Improvements
- `retain_batch()` replacement in `index_items()`
- Tag-filtered `recall()` in `query_relevant_facts()`
- Semantic calibration recall in context_assembly
- Lookback reflect() bug fix (if confirmed)
- Unit tests

### Phase 4: Observability & Polish
- Extend `/memory/stats` with Mental Model metadata
- Mental Model content in UI ("story world state" panel)
- Eval logging for Mental Model refreshes (quality tracking)
- Documentation updates
