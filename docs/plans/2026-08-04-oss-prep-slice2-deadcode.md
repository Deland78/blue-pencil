# OSS Prep — Slice 2 — Retire expand-beat + dead-code polish (execution plan)

Branch `oss-prep/2-deadcode` off slice 1. Spec: `../specs/2026-08-04-oss-release-prep-design.md`. Cascade verified by two independent trace passes.

## DELETE (expand-only; verified 0 other live callers)

- `backend/app/services/story_expand.py` (whole file).
- `backend/app/routers/story.py`: `POST /beats/{beat_id}/expand` (handler `expand_beat`, ~225-245) + `POST /expansions/{job_id}/revert` (handler `revert_expansion`, ~248-266) + `from app.services import ... story_expand` + now-unused imports (`StaleFixError` if unused after) + docstring lines referencing expand/revert.
- `backend/app/services/prompts.py`: `jazz_writer_system_prompt`, `expand_beat_prompt`.
- `backend/app/services/job_service.py`: `gate_and_attach` (only caller was story_expand).
- `frontend/src/workspace/api.ts`: `expandBeat` + `revertExpansion` (both unwired — no `.tsx` caller).
- `backend/tests/e2e/test_app_flow.py`: tests retired GW2 registration/JWT + chapter-generation flow (`/register`, chapters) — dead.

## TEST surgery (landmines from trace — these break on delete)

- Delete `backend/tests/unit/test_story_expand.py` (whole).
- `test_story_router.py`: remove `test_expand_beat_202_job`, `test_expand_unknown_beat_404`, and the revert-block cases.
- `test_prompts.py`: remove jazz_writer / expand_beat_prompt cases.
- `test_continuity_gate.py`: remove `test_report_attached_to_job_result` (calls `gate_and_attach`) + fix any docstring ref.
- `test_provider_errors.py`: remove/rewrite `test_story_expand_binds_the_shared_provider_turn_error` (imports story_expand).
- `test_concept_service.py`: only if `append_expanded_job` is removed (decide in-file).
- Frontend: remove any test referencing `expandBeat`/`revertExpansion`.

## EXTEND the legacy guard (TDD anchor — failing-first)

- `backend/tests/unit/test_legacy_removed.py`: add `"app.services.story_expand"` to `DELETED_MODULES`; add the two routes to `REMOVED_ROUTES` (existing parametrized pattern).

## Other polish

- `backend/app/core/tracing.py`: remove the dead `"openrouter_api_key"` entry from the redaction tuple (setting no longer exists).
- `cd frontend && npm audit fix` (no `--force`): resolves the 4 HIGH advisories (brace-expansion, postcss, react-router/-dom) within existing majors. Re-run lint/tsc/test/build.

## KEEP — documented residuals (not "retired features")

- `continuity_gate.run_gate` + gate machinery — used by `table_pipeline.py` (canon crosscheck).
- `update_beat`, `BeatStatus.DRAFTED` — outline-used.
- `expanded_job_ids` field (model + frontend Beat type + concept concurrency-preservation) — harmless default; removal ripples into frontend type + race-safety code for no user benefit. Flag in PR.
- `document_service.revert_ai_blocks` — generic, tested capability; loses its production caller but stays as library code. Flag in PR.
- `append_expanded_job` — decide in `test_concept_service.py`: delete if its removal doesn't gut the concept concurrency-safety tests; else keep as residual. Record the call in the PR.

## Decisions made during execution

- **`append_expanded_job` + `expanded_job_ids`: KEPT as documented residual.** They are entangled with a ~400-line concurrency data-loss-race regression suite in `test_concept_service.py`, and the `update_project_concept` preservation logic they exercise ALSO guards `status` writes (the outline's beat-status PATCH can still race a concept save). Removing them is deep surgery on a load-bearing save path for zero user benefit — kept to protect the "zero UAT problems" bar. Flagged in the PR; can be excised in a focused follow-up if desired.
- **`document_service.revert_ai_blocks`: KEPT** — generic, tested capability; loses its production caller but stays as library code.
- **`tests/e2e/` directory: DELETED IN FULL (13 files).** Every test targets the retired GW2 architecture (`/register` JWT, "Generate Concept", "Write Chapter", "Chapter Outline"); zero references to any current GW3 surface; not in CI. Self-contained (own conftest/helpers), no unit-test imports.
- **`npm audit`: 2 of 4 HIGH fixed** (postcss, brace-expansion via `npm audit fix`). The 2 react-router advisories (RSC-mode CSRF, GHSA-qwww-vcr4-c8h2) are **not exploitable** — this is a classic Vite SPA, not RSC — and the only fix is react-router **v8 (breaking major)**. NOT forced (per the plan's guardrail); react-router bumped to latest 7.x (7.18.2). Documented residual.
- **`tracing.py`:** removed both dead-provider redaction strings (`openrouter_api_key`, `openai_api_key`).

## Gates

Backend ruff clean + `pytest tests/unit -m "not legacy"` green (1623 passed, 2 legacy deselected); `test_legacy_removed` now asserts expand module+routes gone; frontend lint (0 errors) / tsc / build / test green; `npm audit` HIGH = 2 documented residual. Internal review, then PR (unmerged).

## Internal review round (addressed in follow-up commit)

Internal code review confirmed the retirement is clean (no breaks). Fixes applied:
- **[IMPORTANT] Dead control:** `story.expand` was still in `model_routing_service.DEFAULT_MODEL_ROUTES` + `WORKFLOW_META`, so the Studio Models panel rendered an editable route row for the deleted feature. Removed both entries; swapped the sample workflow in `test_model_routing_service.py` (`story.expand` → `table.writer`); the `WORKFLOW_META == DEFAULT_ROUTES | MANAGED` coverage test still holds.
- **[scope] react-router churn reverted:** the `npm audit fix` had also added an unused direct `react-router` dep + bumped `react-router-dom`; reverted `package.json` to keep only the lockfile fix for postcss + brace-expansion.
- **Stale comments** naming deleted `story_expand` reworded in `concept_service.py`, `voice_anchor_service.py`, `review_pipeline.py`, `models/review.py`.
- **`pytest.ini`:** dropped the now-unused `e2e`/`e2e_live`/`e2e_mocked` markers.

### Deferred (documented, not done here)

- **Dead frontend continuity-read chain** (`ContinuityDoc.tsx` + `fetchLatestReport`/`ExpandResult` in `api.ts` + the `shows('continuity')` branch in `GalleyPane.tsx`): now that `story.expand` jobs can't be produced, this surface only ever shows its empty state, and the Continuity tab was already removed in GW3.8 round-2. It is genuinely dead, but it is entangled with the `GalleyDoc`/`'continuity'` doc-kind union used across selection/citation/galley switching, so removing it safely is a distinct dead-UI-surface change with real regression surface. Deferred to protect the zero-UAT-problems bar; flagged for a focused follow-up (its stale `story_expand` comments go with it).
