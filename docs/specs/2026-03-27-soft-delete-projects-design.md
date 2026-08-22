# Soft-Delete Projects Design

**Goal:** Replace hard-delete with soft-delete for projects. Deleted projects are recoverable for 15 days, then permanently purged via lazy cleanup on next dashboard load.

## Backend

### New Fields on Project Document

Two nullable fields added to every project document in MongoDB:

- `deleted_at: datetime | null` — timestamp when user requested deletion. `null` means active.
- `delete_scheduled: datetime | null` — `deleted_at + 15 days`. When permanent deletion becomes eligible. `null` means active.

No migration needed — existing documents implicitly have `null` for both fields. Do not use a sparse index on `deleted_at` — the null-equality filter `{"deleted_at": None}` relies on matching documents where the field is absent, which sparse indexes exclude.

`delete_scheduled` is stored rather than computed at query time so the lazy purge filter can be a simple indexed comparison (`delete_scheduled < now`) without computing `deleted_at + 15 days` in every query.

### Modified Endpoints

**`DELETE /projects/{project_id}`** — Soft-delete (was hard-delete)

First checks if the project is already soft-deleted (`deleted_at` is not null). If so, returns 409 Conflict with the existing `delete_scheduled` value — does not reset the deletion clock.

Otherwise, sets `deleted_at = now` and `delete_scheduled = now + 15 days` via `$set`. Does NOT remove the document, does NOT clean up ChromaDB/Hindsight. Returns `{"message": "Project marked for deletion", "delete_scheduled": "<iso datetime>"}`.

**`GET /projects`** — Filter + lazy purge

1. Before querying, run lazy purge (see details below).
2. Query active projects: `{"owner_id": user_id, "deleted_at": None}` (covers both explicit `null` and field-not-present via MongoDB's null equality semantics).

**`GET /projects/{project_id}`** — Block access to deleted projects

Add `"deleted_at": None` to the query filter. If the project exists but is soft-deleted, return 404. This prevents accessing deleted project detail pages via bookmarks or direct URLs.

### New Endpoints

**IMPORTANT:** These must be declared BEFORE `GET /projects/{project_id}` in `projects.py` to avoid FastAPI treating `"pending-deletions"` as a `project_id` path parameter.

**`GET /projects/pending-deletions`** — List soft-deleted projects

Query: `{"owner_id": user_id, "deleted_at": {"$ne": None}, "delete_scheduled": {"$gte": now}}`

Returns list of `{id, title, deleted_at, delete_scheduled}` — minimal data for the pending deletions view.

**`POST /projects/{project_id}/restore`** — Restore a soft-deleted project

Query filter: `{"_id": ObjectId(project_id), "owner_id": user_id, "deleted_at": {"$ne": None}}` — returns 404 if project not found OR if project is not soft-deleted (restoring an active project is a no-op error, not a silent success).

Clears `deleted_at` and `delete_scheduled` via `$unset`. Returns the restored project.

### Lazy Purge Details

Runs inside `list_projects` before the main query. Steps:

1. Find all projects for this user where `deleted_at` is not null AND `delete_scheduled < now`. Collect their `_id` values.
2. Run `delete_many` on the collected IDs to remove from MongoDB first.
3. For each purged project ID: call `memory_service.delete_project_collection(project_id)` (non-blocking, swallow errors). ChromaDB/Hindsight cleanup happens AFTER MongoDB removal so that if `delete_many` fails, no data is orphaned.
4. Log count of purged projects.

This means permanent deletion only happens when the user loads the dashboard. Orphaned projects from inactive users accumulate — add a follow-up task for an admin purge script once user count grows beyond single-user development.

## Frontend

### Dashboard — Delete Button

Each project card in `Dashboard.tsx` gets a trash icon button in the top-right corner. Since the card is wrapped in a `<Link>`, the delete button's click handler must call `e.stopPropagation()` and `e.preventDefault()` to prevent navigation.

Clicking opens a confirmation dialog: "Delete {title}? It will be recoverable for 15 days."

On confirm: `DELETE /projects/{id}` with loading state on the button (disabled while request in flight). On success, remove card from local state. On failure, show error via `Alert` component without removing the card.

### Dashboard — Pending Deletions Button

A "Pending Deletions (N)" button appears in the dashboard header, next to "New Project". Only visible when count > 0. The count comes from `getPendingDeletions` called on dashboard mount alongside `getProjects`. Clicking navigates to a pending deletions view (inline panel or separate route — follow existing routing patterns).

### Pending Deletions View

Simple list showing:
- Project title
- Deleted date
- Days remaining (computed from `delete_scheduled`)
- "Restore" button per row

Empty state when no pending deletions: "No pending deletions."

Restore calls `POST /projects/{id}/restore` → removes item from pending list. User can navigate back to dashboard to see the restored project.

### API Functions

Add to `frontend/src/api.ts`:
- `deleteProject(projectId, token)` — `DELETE /projects/{id}` (already exists, behavior changes server-side)
- `getPendingDeletions(token)` — `GET /projects/pending-deletions`
- `restoreProject(projectId, token)` — `POST /projects/{id}/restore`

### Types

Add to `frontend/src/types.ts`:
- `PendingDeletion: { id: string; title: string; deleted_at: string; delete_scheduled: string }`

## Files Affected

### Backend
| File | Change |
|---|---|
| `backend/app/routers/projects.py` | Modify `delete_project` (soft-delete with 409 on double-delete), modify `list_projects` (filter + lazy purge), modify `get_project` (filter deleted), add `pending_deletions` and `restore_project` endpoints (BEFORE `{project_id}` routes) |
| `backend/app/models/project.py` | Add `deleted_at` and `delete_scheduled` optional fields to Project model |

### Frontend
| File | Change |
|---|---|
| `frontend/src/pages/Dashboard.tsx` | Add delete button per card (with event isolation), confirmation dialog, loading/error state, pending deletions button with count |
| `frontend/src/api.ts` | Add `getPendingDeletions`, `restoreProject` functions |
| `frontend/src/types.ts` | Add `PendingDeletion` type |
| `frontend/src/components/PendingDeletions.tsx` | New component: pending deletions list with restore buttons, empty state |

### Tests
| File | Change |
|---|---|
| `backend/tests/unit/test_projects_soft_delete.py` | Tests for soft-delete, double-delete (409), lazy purge, pending-deletions, restore, restore-active-project (404), deleted project detail (404) |
