# Ghost-Writer Refactor: Clarity & Organization

**Date:** 2026-03-15
**Approach:** Service Layer Extraction (Approach A)

## Problem Statement

The Ghost-Writer backend has two oversized router files (`agents.py` at 960 lines, `projects.py` at 1,061 lines) that mix HTTP handling, business logic, orchestration, database operations, tracing, and error handling in single functions up to 155 lines long. The frontend has a 1,884-line monolithic `ProjectDetail.tsx`. There are 49 repetitive try/catch blocks and several services without unit tests.

## Goals

1. Route handlers become thin (10-20 lines): validate input, call service, return response
2. Business logic lives in focused service modules with clear interfaces
3. `ProjectDetail.tsx` splits into tab components (~200-400 lines each)
4. Repetitive error handling replaced by a decorator
5. Remaining REVIEW_FIXES_PLAN items completed
6. Missing unit tests added for services

## Non-Goals

- Domain-driven restructure (reorganizing by concept/outline/chapter domains)
- API contract changes (all endpoints keep the same request/response shapes)
- Frontend state management overhaul (Context API stays)
- New features

## Architectural Constraints

**Dependency direction (invariant):** `routers -> new services -> orchestrator -> existing services`. No lateral imports between new service modules. Orchestrator must never import from the new services.

**Data access:** New service modules access MongoDB directly via the global `db` singleton (same pattern as existing code). Services are business logic + data access in a single layer. This is a conscious decision appropriate for the current codebase size; a repository layer would be over-engineering.

---

## Phase 1: Backend Service Extraction

### 1-FIRST. Async/Sync Audit

**Must complete before any extraction.** Determine the async/sync nature of each method to be extracted, since this dictates service method signatures.

Orchestrator methods that are `async def` (use `await` internally):
- `generate_concept_pitches` (orchestrator.py)
- `generate_enhanced_story_concept` (orchestrator.py)

Orchestrator methods that are plain `def` (sync CrewAI `crew.kickoff()`):
- `generate_chapter_outline`
- `write_chapter`
- `run_outline_continuity`
- `review_user_content`

**Resulting service method signatures:**
- `generation_service.generate_concept_pitches` -> `async def` (awaits async orchestrator)
- `generation_service.generate_concept` -> `async def` (awaits async orchestrator)
- `generation_service.generate_outline` -> `def` (calls sync orchestrator)
- `generation_service.generate_chapter` -> `def` (calls sync orchestrator)
- `generation_service.rewrite_chapter` -> `def` (calls sync orchestrator)
- `generation_service.submit_user_content` -> `async def` (uses `asyncio.to_thread`)
- `generation_service.request_ai_review` -> `def` (calls sync orchestrator)
- All `approval_service` methods -> `def` (sync DB + optional sync orchestrator)
- All `content_service` methods -> `def` (sync DB only)

Route handlers match their service: `async def` if calling async service, `def` otherwise.

### 1a. Error Handling Decorator

**New file:** `backend/app/services/error_handling.py`

Must handle both sync and async handlers:

```python
import functools, inspect, logging
from fastapi import HTTPException

logger = logging.getLogger(__name__)

def handle_endpoint_errors(operation_name: str):
    """Decorator for consistent route error handling.

    - Re-raises HTTPException as-is
    - Catches all other exceptions, logs with exc_info, returns sanitized 500
    """
    def decorator(func):
        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                try:
                    return await func(*args, **kwargs)
                except HTTPException:
                    raise
                except Exception as e:
                    logger.error(f"[{operation_name}] {e}", exc_info=True)
                    raise HTTPException(status_code=500, detail="An internal error occurred")
            return async_wrapper
        else:
            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                try:
                    return func(*args, **kwargs)
                except HTTPException:
                    raise
                except Exception as e:
                    logger.error(f"[{operation_name}] {e}", exc_info=True)
                    raise HTTPException(status_code=500, detail="An internal error occurred")
            return sync_wrapper
    return decorator
```

This eliminates ~49 try/catch blocks across both routers.

### 1b. Project Lookup Helper

**New file:** `backend/app/services/project_helpers.py`

Extract:
- `get_project_or_404(project_id, owner_id)` — used by both routers. Currently duplicated in `agents.py` (as `get_project`) and inline in multiple `projects.py` endpoints.
- `serialize_project(project)` — currently in `projects.py`, a data utility not router logic.

### 1c. Generation Service

**New file:** `backend/app/services/generation_service.py`

Extracted from `routers/agents.py`. Contains business logic for generation endpoints:

| Method | Async? | Extracted from | Lines moved |
|--------|--------|---------------|-------------|
| `generate_concept_pitches(project, idea, genre, target_audience)` | `async def` | agents.py generate-concept-pitches handler | ~40 |
| `generate_concept(project, idea, genre, target_audience, chapter_counts, selected_pitch)` | `async def` | agents.py generate-concept handler | ~90 |
| `generate_outline(project, genre, target_audience, chapter_number, title, focus)` | `def` | agents.py generate-outline handler | ~145 |
| `generate_chapter(project, genre, target_audience, chapter_outline, length_range)` | `def` | agents.py generate-chapter handler | ~115 |
| `rewrite_chapter(project, chapter_index)` | `def` | agents.py rewrite-chapter handler | ~120 |
| `generate_diff_files(project, chapter_index)` | `def` | agents.py chapters/{}/diff-files handler | ~30 |
| `submit_user_content(project, request_data)` | `async def` | agents.py submit-user-content handler | ~200 |
| `request_ai_review(project, content, content_type)` | `def` | agents.py request-ai-review handler | ~30 |

Each method:
- Receives a project dict + relevant parameters
- Creates the Orchestrator, calls it
- Handles review fallbacks
- Builds the DB update document
- Performs the DB write
- Fires tracing events
- Returns the response dict

The route handler becomes:
```python
@router.post("/{project_id}/generate-concept")
@handle_endpoint_errors("generate_concept")
async def generate_concept(project_id: str, request: GenerateRequest, current_user: User = Depends(get_current_user)):
    project = get_project_or_404(project_id, current_user.id)
    return await generation_service.generate_concept(
        project=project,
        idea=request.idea,
        genre=request.genre,
        selected_pitch=request.selected_pitch,
    )
```

### 1d. Approval Service

**New file:** `backend/app/services/approval_service.py`

Extracted from `routers/projects.py`. Contains operations that change approval status and may trigger continuity/story-bible generation:

| Method | Extracted from | Lines moved |
|--------|---------------|-------------|
| `approve_concept(project_id, concept_id, owner_id)` | projects.py approve_concept endpoint | ~60 |
| `approve_outline(project_id, created_at, owner_id)` | projects.py approve_outline endpoint | ~85 |
| `approve_chapter(project_id, created_at, owner_id)` | projects.py approve_chapter endpoint | ~80 |
| `request_concept_rewrite(project_id, concept_id, feedback, owner_id)` | projects.py rewrite endpoint | ~70 |

### 1e. Content Service

**New file:** `backend/app/services/content_service.py`

Extracted from `routers/projects.py`. Handles content save/update and version revert operations (both are content lifecycle operations sharing the same "find item in embedded array, update DB" pattern):

| Method | Extracted from |
|--------|---------------|
| `save_concept_content(project_id, concept_id, data, owner_id)` | projects.py save_concept_content |
| `save_outline_content(project_id, created_at, data, owner_id)` | projects.py save_outline_content |
| `save_chapter_content(project_id, created_at, data, owner_id)` | projects.py save_chapter_content |
| `update_story_bible(project_id, items, owner_id)` | projects.py update_story_bible |
| `revert_concept(project_id, concept_id, owner_id)` | projects.py revert_concept |
| `revert_outline(project_id, outline_id, owner_id)` | projects.py revert_outline |
| `revert_chapter(project_id, chapter_id, owner_id)` | projects.py revert_chapter |

### 1f. Endpoints Remaining in Routers

These endpoints are already thin (< 20 lines) and stay in their router files without extraction:

**In `projects.py`:**
- `create_project`, `list_projects`, `get_project`, `update_project`, `delete_project` — basic CRUD
- `get_memory_stats`, `reindex_memory`, `query_memory`, `build_context_pack_endpoint` — memory endpoints (thin wrappers around memory_service)

**In `agents.py`:**
- Request model definitions (`GenerateRequest`, `ReviewRequest`, etc.) stay in the router file

### 1g. New `__init__.py`

**New file:** `backend/app/services/__init__.py` — empty, for consistency with project conventions.

### 1h. Update Existing Tests

Tests that directly import router functions must be updated during Phase 1 (not deferred to Phase 3):
- `tests/unit/test_concept_endpoints.py` — imports `approve_concept`, `request_concept_rewrite` from `app.routers.projects`
- Any other test files importing handler functions directly

These tests should be updated to either:
- Import from the new service modules, or
- Continue testing through the router (using TestClient), which doesn't require import changes

### Expected Result

| File | Before | After |
|------|--------|-------|
| `routers/agents.py` | 960 lines | ~200 lines (request models + thin handlers) |
| `routers/projects.py` | 1,061 lines | ~250 lines (request models + thin handlers) |
| `services/generation_service.py` | new | ~550 lines |
| `services/approval_service.py` | new | ~300 lines |
| `services/content_service.py` | new | ~300 lines |
| `services/project_helpers.py` | new | ~100 lines |
| `services/error_handling.py` | new | ~50 lines |

---

## Phase 2: Frontend Decomposition

### 2a. Extract Utility Functions

**New file:** `frontend/src/utils/formatters.tsx`

Move from `ProjectDetail.tsx` top-level:
- `toDisplayString()`
- `parseOutlineJson()` / `getOutlineJson()`
- `extractStoryBibleSource()`
- `formatOutlineReview()`
- `formatChapterReview()`
- `renderOutlineContent()`
- `extractChapterName()`
- `formatApprovalTime()`

These are ~400 lines of pure utility functions with no component state dependencies.

### 2b. Extract Tab Components

Split the main component render into tab components:

| Component | File | Content |
|-----------|------|---------|
| `ConceptTab` | `frontend/src/pages/project/ConceptTab.tsx` | Concept pitch selection, ConceptReview, ConceptEditor, approval/revert/rewrite actions |
| `OutlineTab` | `frontend/src/pages/project/OutlineTab.tsx` | Outline selector, display, approval, generation |
| `ChapterTab` | `frontend/src/pages/project/ChapterTab.tsx` | Chapter display, editing, rewrite, diff, co-writing |
| `StoryBibleTab` | `frontend/src/pages/project/StoryBibleTab.tsx` | Story bible viewer/editor, save functionality |
| `MemoryTab` | `frontend/src/pages/project/MemoryTab.tsx` | Semantic memory stats display |
| `OverviewTab` | `frontend/src/pages/project/OverviewTab.tsx` | Project status card, overview info |

**Shared props interface:**
```typescript
interface TabProps {
    project: Project;
    projectId: string;
    token: string;
    refreshProject: () => Promise<void>;
    generating: string | null;
    setGenerating: (v: string | null) => void;
    setError: (v: string | null) => void;
    setInfoMessage: (v: string | null) => void;
    activeTab: string;
    setActiveTab: (v: string) => void;
}
```

Each tab manages its own local state (selected index, editing state, draft content). The `activeTab`/`setActiveTab` props enable cross-tab navigation (e.g., "Go to Outlines" button in ConceptTab).

### Expected Result

| File | Before | After |
|------|--------|-------|
| `ProjectDetail.tsx` | 1,884 lines | ~200 lines (tab shell + loading + shared state) |
| `project/ConceptTab.tsx` | new | ~350 lines |
| `project/OutlineTab.tsx` | new | ~300 lines |
| `project/ChapterTab.tsx` | new | ~350 lines |
| `project/StoryBibleTab.tsx` | new | ~200 lines |
| `project/MemoryTab.tsx` | new | ~80 lines |
| `project/OverviewTab.tsx` | new | ~100 lines |
| `utils/formatters.tsx` | new | ~400 lines |

---

## Phase 3: Test Coverage

### 3a. New Service Tests

Written alongside extraction in Phase 1 (TDD: tests first, then extract). Basic smoke tests per service method to catch regressions immediately.

| Test file | Covers |
|-----------|--------|
| `tests/unit/test_generation_service.py` | All generation_service methods, mock Orchestrator |
| `tests/unit/test_approval_service.py` | All approval workflows, mock DB |
| `tests/unit/test_content_service.py` | Content save/update/revert operations, mock DB |
| `tests/unit/test_error_handling.py` | Decorator behavior: HTTPException pass-through, generic 500, logging, async+sync |
| `tests/unit/test_project_helpers.py` | get_project_or_404, serialize_project |

### 3b. Existing Service Tests (Currently Missing)

| Test file | Covers |
|-----------|--------|
| `tests/unit/test_memory_service.py` | ChromaDB indexing, retrieval, deletion |
| `tests/unit/test_markdown_parser.py` | Markdown parsing edge cases |

### 3c. Frontend Tests

Add Vitest tests for the extracted tab components and utility functions, focusing on:
- `formatters.tsx` pure functions
- Tab component rendering with mock project data
- User interaction flows (approve, generate, edit)

---

## Phase 4: Cleanup & Remaining Review Fixes

Items remaining from REVIEW_FIXES_PLAN.md (Fixes 1-20 already completed in commits `4b3f7a0`, `0f46a2d`, `ba57918`):

| Item | File | Change |
|------|------|--------|
| `asyncio.get_event_loop()` deprecation | concept_validator.py | Use `get_running_loop()` |
| MongoDB indexes | database.py | Add `create_index` calls in `connect()` |
| LLM timeouts | llm_service.py | Add `timeout=120`, `max_retries=2` |
| Access token lifetime | config.py | Reduce to 30 minutes |
| String comparison consistency | projects.py | Use string comparison for concept._id |
| Remove sync file I/O in middleware | main.py | Replace request_log.txt writes with logger |
| min_length=1 on concept field | models/concept.py | Add Pydantic constraint |

---

## Implementation Order & Dependencies

```
Phase 1-FIRST (async audit)
    |
    v
Phase 1a (error_handling.py) ─┐
Phase 1b (project_helpers.py) ┼─> Phase 1c-1e (services + tests written alongside)
                               |   Phase 1h (update existing tests)
                               └─> Commit: "refactor: extract backend services"

Phase 2a (formatters.tsx) ────> Phase 2b (tab components) ─> Commit: "refactor: decompose ProjectDetail"

Phase 3b (existing service tests) + Phase 3c (frontend tests)
    └─> Commit: "test: add unit tests for services and components"

Phase 4 (cleanup) ── independent, can run in parallel with Phase 2
    └─> Commit: "fix: complete review plan items and cleanup"
```

## Commit Strategy

One commit per phase, each with passing tests:
1. `refactor: extract backend services from route handlers`
2. `refactor: decompose ProjectDetail into tab components`
3. `test: add unit tests for services and frontend components`
4. `fix: complete review plan items and cleanup`

## Skills & Agents Used

| Phase | Skill/Agent | Purpose |
|-------|------------|---------|
| Planning | `superpowers:writing-plans` | Detailed implementation plan |
| Execution | `superpowers:executing-plans` | Execute with checkpoints |
| Per-phase | `superpowers:test-driven-development` | Tests before implementation |
| Parallel | `superpowers:dispatching-parallel-agents` | Backend + frontend in parallel |
| Review | `superpowers:requesting-code-review` | After each phase |
| Debug | `superpowers:systematic-debugging` | If tests break |
| Completion | `superpowers:verification-before-completion` | Final verification |
| Sub-agents | `code-refactoring:legacy-modernizer` | File splits and extractions |
| Sub-agents | `comprehensive-review:architect-review` | Validate architecture |
| Sub-agents | `feature-dev:code-explorer` | Trace dependencies |
