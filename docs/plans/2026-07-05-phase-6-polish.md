# Phase 6 — Polish Pass Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax. Frontend tasks additionally invoke the `frontend-design` skill (UI is aesthetic work). TDD throughout; one commit per task with the trailer `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`.

**Goal:** Ship roadmap **Phase 6 — "Polish pass"**: make every *redesign* surface production-clean — every FDD empty/loading/error state present, no dead controls / native dialogs / **raw provider errors** / server file paths surfaced, dead legacy code removed, the four Phase-5-review carry-ins (N1–N4) fixed, and a perf pass proving no idle network chatter and a project-open budget met with Phase-3/4 data.

**Architecture:** Mostly targeted fixes on shipped surfaces plus one cross-cutting change — a shared **user-facing error translator** applied at every boundary that currently leaks a raw provider/exception string (the new routers `canon/jazz/voice/story/reviews`, and the background `job_service` failure field), mirroring the *good* pattern `jazz_pipeline` already uses. No new subsystems.

**Tech Stack:** FastAPI + sync PyMongo (handlers `def`) + mongomock unit tests; Anthropic SDK provider via `provider_factory` (never billed in unit tests — monkeypatch). React 19 + TS + vitest; ESLint hook on frontend edits.

---

## Scope decisions (READ FIRST — some are judgment calls, flagged for the reviewer)

**Roadmap Phase-6 Done-means (the acceptance test):**
1. A written checklist walk of every FDD state row (empty/loading/error), checked off by someone other than the implementer.
2. Lighthouse/devtools: no recurring network chatter at idle; project open under the Phase-1 budget (< 1s, roadmap §Phase-1 DM5) with Phase-3/4 data present.

**IN SCOPE (this plan):**
- **P0** Dead-code removal (route-orphaned legacy components + dead `api.ts` exports + zero-importer backend orphan + stale stub comments).
- **P1** Raw-error sanitization across the redesign routers + `job_service` (the one genuine current-phase kill-list violation).
- **P2** FDD state-row gaps on the redesign surfaces (Library empty secondary link, Canon Ask spinner+retry, wording deltas, Library HTTP-status fallback).
- **P3** N1–N4 fixes (dismiss state-guard, models validate-before-persist, voice queue project-scoping, ReviewRail unmount guards).
- **P4** Perf pass (verify + evidence) on redesign surfaces.
- **P5** Closer: the written state-row checklist, perf measurement, evidence doc.

**PARTIALLY IN SCOPE — the legacy `/projects/:id` idle poll (corrected after plan review B1):**
- The legacy long-form tabs UI still has the audit's `setInterval(fetchProject, 3000)` poll (`pages/ProjectDetail.tsx:52`). **Correction:** `projectFormat.ts:10` routes only `short_story`/`flash_fiction` to the clean `/write/:id`; **`novel`** (a supported form — the roadmap Deferred list at roadmap:111 defers only *novella/trilogy*, NOT novel) and any untyped project route to this legacy poll. So Done-means #2 "no recurring network chatter **at idle**" IS reachable by a supported form and must be delivered. **Decision: neutralize the idle poll** — gate the interval to run only while a generation/job is active and `clearInterval` at idle (task **P4c**, a polish-sized change). This satisfies "no chatter at idle" for novel-form WITHOUT retiring the legacy UI. The rest of the legacy tabs UI stays Deferred.
- **Still Deferred (out of scope):** the legacy UI's *non-idle* raw orchestrator errors (its router `agents.py` already carries `@handle_endpoint_errors`, so unexpected errors are already generic-500 sanitized) and any broader legacy-UI redesign; `ConceptEditor` deletion (still live there).

**OUT OF SCOPE — Deferred (documented decisions; `AskUserQuestion` was unavailable in this session, so these are the author's calls — reviewer sanity-checked):**
- **Job-tray live progress string** ("pass 2/3 · $0.41 so far") + **cancel button** — FDD-specified but need a new SSE "progress" producer across pipelines and job-cancellation semantics (feature work, not polish). Deferred; the checklist marks these PARTIAL/MISSING honestly.
- **Rail "one panel at a time" switcher**; **jazz stale-running self-heal**; **global round-counter starving `develop`**; **per-repair granular revert**; **prompt caching (`cache_control`)** — feature/robustness/optimization items carried from Phases 3–5; not required by the Done-means. Deferred to a post-redesign fast-follow.
- **`ConceptEditor` deletion** — still live on the legacy `/projects/:id` OverviewTab; can't delete until the legacy route is retired (tied to the long-form decision above). Deferred.
- **Legacy backend removal** (CrewAI `agents.router`, JWT `auth.router`, `story_bible` array + Hindsight) — larger retirement, out of a polish pass except the single zero-importer orphan `story_bible_utils.py` (P0).

**Suite baselines (gate after every task — zero new failures):** backend **19** legacy failed / 1552 passed; frontend vitest **24** legacy failed / **371** passed; `tsc --noEmit` **0**; ESLint **0** on touched files.

**Standing rules:** never `git add -A`; never stage the other-session working-tree files (`backend/app/models/project.py`, `requirements.txt`, `scripts/seed_diagnostic_*.py`, `config/skills/`, the CLI-provider plan md — note `concept_utils.py` is now committed on this branch's ancestor); never push; every DB handler sync `def`; unit tests never bill.

---

## File structure

**Backend**
- Create `backend/app/services/user_errors.py` — the shared `to_user_message(exc) -> str` translator (P1).
- Modify `backend/app/routers/{canon,jazz,voice,story,reviews}.py` — sanitize user-facing error details (P1, P3-N).
- Modify `backend/app/services/job_service.py` — store a sanitized user-facing failure message + keep raw in a debug/log field (P1).
- Modify `backend/app/routers/studio.py` (N2), `backend/app/services/voice_anchor_service.py` (N3 scoping).
- Delete `backend/app/services/story_bible_utils.py` (P0, zero-importer orphan — confirm first).

**Frontend**
- Delete `frontend/src/pages/CalibrationPage.tsx`, `frontend/src/components/RulesManager.tsx`, `frontend/src/components/CalibrationBrowser.tsx`, `frontend/src/components/ChapterEditor.tsx` (P0); prune dead exports in `frontend/src/api.ts` (P0).
- Modify `frontend/src/workspace/LibraryPage.tsx` (P2 empty link, P2 HTTP-status fallback via `api.ts`), `frontend/src/workspace/CanonRail.tsx` (P2 Ask spinner+retry), `frontend/src/workspace/{ManuscriptEditor,JazzRoom}.tsx` (P2 wording), `frontend/src/workspace/ReviewRail.tsx` (P3-N4), `frontend/src/workspace/api.ts` (P2 fallback message), `frontend/src/pages/ProjectDetail.tsx` (P4c idle-poll gate — the ONLY legacy-UI file this plan touches).
- Docs comments cleanup: `VoiceRail.tsx:3-4`, `WorkspacePage.tsx:6,235`, `theme.css:269` (P0 stale stub narration).

**Docs**
- Create `docs/plans/2026-07-05-phase-6-evidence.md` (P5) — the state-row checklist + perf measurement.

---

## Task P0: Dead-code removal

**Files:** delete the four frontend components + `story_bible_utils.py`; prune `frontend/src/api.ts` exports; add a guard test.

Confirmed dead (inventory grep, zero live-route importers): `pages/CalibrationPage.tsx`, `components/RulesManager.tsx`, `components/CalibrationBrowser.tsx` (only refs are the `App.tsx` redirect comment + an inert `vi.mock` in `routeAudit.test.tsx`), `components/ChapterEditor.tsx` (zero importers). Dead `api.ts` exports (zero importers outside file): `deleteProject`, `generateConceptPitches`, `saveOutlineContent`, `saveChapterContent`, `revertOutline`, `revertChapter`, `requestAIReview`, `submitSatisfaction`, `reindexMemory`, `queryMemory`, `buildContextPack`, and the calibration chain that only fed the deleted components (`getProjects`, `listCalibrationExamples`, `updateCalibrationExample`, `deleteCalibrationExample`, `listEditorialRules`, `createEditorialRule`, `updateEditorialRule`, `deleteEditorialRule`). Backend `story_bible_utils.py` — zero importers.

- [ ] **Step 1 — verify zero importers before each deletion.** For each target, grep the whole repo (`rg <name>`); confirm the only hits are the file itself, comments, or the inert `vi.mock`. If any live importer exists, STOP and report (do not delete). Also confirm `SatisfactionRating.tsx` (the sole `submitSatisfaction` consumer) is itself unrendered before pruning that export.
- [ ] **Step 2 — write the guard test** `frontend/src/__tests__/deadCodeRemoved.test.ts`: assert (via a dynamic import attempt or a resolved-path check) that `pages/CalibrationPage`, `components/RulesManager`, `components/CalibrationBrowser`, `components/ChapterEditor` no longer resolve. Run → RED (they still exist).
- [ ] **Step 3 — delete** the four components; remove the now-inert `vi.mock('../pages/CalibrationPage'|'../components/...')` lines from `routeAudit.test.tsx` (keep the redirect assertions; the redirect target `Navigate` needs no mock). Delete the dead `api.ts` exports and any now-unused imports/types they pulled in (`types.ts` `EditorialRule`/`CalibrationExample` only if no live importer remains — grep first). Delete `backend/app/services/story_bible_utils.py`.
- [ ] **Step 4 — remove stale stub doc-comments** narrating the retired `RAIL_STUBS` era: `VoiceRail.tsx:3-4`, `WorkspacePage.tsx:6,235`, `theme.css:269` (comment text only — do not touch the `WorkspacePage.test.tsx:76` regression guard that asserts `bp-rail-stub` absence).
- [ ] **Step 5 — gates:** `cd frontend && npx vitest run` (24 failed / 371-passed baseline held; the guard test now GREEN; route-audit still green), `npx tsc --noEmit` (0), `npx eslint <changed>`; `cd backend && python -m pytest tests/unit -q` (19 baseline — confirm nothing imported `story_bible_utils`). Commit: `chore(phase-6): remove route-orphaned legacy components + dead api exports + story_bible_utils`.

---

## Task P1: Raw provider/server error sanitization (kill-list — the one real current-phase violation)

**Files:** create `backend/app/services/user_errors.py`; modify `routers/{canon,jazz,voice,story,reviews}.py`, `services/{job_service,review_pipeline}.py`; extend the relevant unit tests. `frontend/src/workspace/FixDiffOverlay.tsx` doc-comment reconciled.

**The leak (inventory-traced + plan-review B2):** `anthropic_sdk_provider.py:181-183` raises `f"Anthropic SDK error: {last_error}"`; embedded in `RuntimeError`s (`canon_service`, `continuity_gate`, `canon_extraction`, `voice_anchor_service`, `review_pipeline`). It reaches the UI at THREE kinds of boundary:
1. **Deliberate raw HTTPException details:** `canon.py:255,278` interpolate `{exc}` into `HTTPException(detail=...)` → `CanonRail.tsx:56`.
2. **Background job error field:** `job_service.py:112` stores `"error": str(exc)` → `ReviewRail.tsx:292`/`JobTray.tsx`.
3. **Persisted review error field (B2 — was missed):** `review_pipeline.py:340` AND `reviews.py:187` do `set_status(review_id, "failed", error=str(exc)[:500])`, served whole by `GET /reviews/{id}` (`reviews.py:209-217`) and typed at `api.ts:275` (`error?: string|null`).

The `@handle_endpoint_errors` decorator only sanitizes *non-HTTPException* exceptions (it re-raises HTTPException verbatim AND maps `ValueError→400 str(e)`), so the deliberate raw-detail HTTPExceptions and the two stored-error fields bypass it. `jazz_pipeline.py:576-582` is the *good* pattern to generalize.

**PROVIDER-vs-DOMAIN (plan-review A1/A2 — critical):** translate ONLY provider/unexpected-exception strings. **Preserve** hand-authored domain messages — the safe/useful `ValueError`s and guard 4xx/409 details at `story.py:122,145,214`, `canon.py:195,229` ("concept changed under you", "invalid importance", reject-guards) are NOT leaks; do not genericize them. The translator applies at the boundaries listed above where the source is a caught provider/internal exception, not at every `str(exc)`. Also ensure a provider error never escapes as a bare `ValueError` into the decorator's `400 str(e)` path.

- [ ] **Step 1 — write the translator test** `backend/tests/unit/test_user_errors.py`: `to_user_message` maps (a) a provider RuntimeError containing "Anthropic SDK error: …" → a human sentence with NO "Anthropic SDK error", no stack, no path, no model id; (b) a timeout-ish error → "…timed out…"; (c) an arbitrary Exception → a generic "Something went wrong…" line. Assert the output never contains `\\` , `/app/`, `C:\\`, "Traceback", or "Anthropic". Run → RED.
- [ ] **Step 2 — implement** `backend/app/services/user_errors.py`: `to_user_message(exc: BaseException) -> str` with a small mapping (timeout/rate-limit/overloaded → specific sentences; everything else → one generic sentence). Pure, no I/O. GREEN.
- [ ] **Step 3 — sanitize the router boundaries (RED test first).** For each user-facing `HTTPException(detail=...)` in `canon.py` (`:251-256,275-279`) and any sibling in `jazz.py`/`voice.py`/`story.py`/`reviews.py` that interpolates an exception/provider string, replace the raw detail with `to_user_message(exc)` (keep the status code; log the raw via `logger.error(..., exc_info=True)`). Add `@handle_endpoint_errors("<op>")` to the new routers' handlers that call the provider, so genuinely-unexpected exceptions become the generic 500 too. Test (`test_canon_router`/etc.): a monkeypatched provider raising `RuntimeError("Anthropic SDK error: 529 overloaded")` yields a response whose `detail` is human and leak-free. RED → GREEN.
- [ ] **Step 4 — sanitize the two stored-error fields (RED first).** (a) `job_service.py:112`: store `error = to_user_message(exc)` in the served field, raw only in logs. (b) **B2 — the review error field:** `review_pipeline.py:340` and `reviews.py:187` `set_status(review_id, "failed", error=str(exc)[:500])` → wrap with `to_user_message(exc)` (raw to logs); this field is served by `GET /reviews/{id}`. Tests: a job/review whose target raises the provider RuntimeError ends `failed` with a human, leak-free `error`. RED → GREEN. Verify the frontend render paths (`ReviewRail.tsx:292,316,389`, `JobTray.tsx`, and the review-detail `error`) show sanitized text.
- [ ] **Step 5 — reconcile the frontend "server's own words" stance.** `FixDiffOverlay.tsx:10,27,96-99` documents deliberately surfacing the server detail. Since the server detail is now sanitized, update that comment to reflect that the server guarantees a human message (no behavior change needed in the component — it already renders `detail`). Confirm no frontend path prepends "status N" to a server-provided message (the Library fallback is P2).
- [ ] **Step 6 — gates + commit.** Backend 19-baseline (+ new tests green), vitest 24-baseline, tsc 0, eslint 0. Commit: `fix(phase-6): translate provider/internal errors at every user-facing boundary (kill-list)`.

---

## Task P2: FDD state-row gaps (redesign surfaces)

**Files:** `LibraryPage.tsx`, `workspace/api.ts`, `CanonRail.tsx`, `ManuscriptEditor.tsx`, `JazzRoom.tsx` + their tests. Invoke `frontend-design`.

- [ ] **P2a — Library empty secondary link (FDD `fdd.md:43`).** The empty state (`LibraryPage.tsx:135-144`) is missing the FDD's secondary "or open the Jazz room to find an idea (creates a scratch project)". Add a secondary action that creates a minimal `short_story` project (default placeholder title/genre/audience/description, `story_type:"short_story"`, wc 1000–15000 — the shape proven in the Phase-5 evidence run) via `createProject`, then navigates to `/write/:id` (jazz opened). RED test: empty Library renders `bp-lib-empty-jazz`; clicking it calls create + navigates. Keep it minimal — no new backend.
- [ ] **P2b — Canon Ask spinner + retry (FDD `fdd.md:117`).** `CanonRail.tsx:457-472`: Ask loading shows only "Asking…" text (FDD wants a visible spinner) and its error has no retry button (unlike Browse/Queue). Add a spinner element to the Ask loading state and a retry button to its error state. RED tests: `bp-ask-spinner` present while asking; `bp-ask-retry` re-invokes the last question.
- [ ] **P2c — Library HTTP-status fallback → human (`workspace/api.ts:70`).** `ManuscriptApiError` falls back to `` `Request failed with status ${status}` `` when the backend omits `detail` — a raw HTTP string reaching the UI. Replace with a human default ("Something went wrong talking to the server. Try again."); keep the numeric status only in a non-displayed field for debugging. RED test: a 500 with no JSON detail surfaces the human message, not "status 500".
- [ ] **P2d — wording deltas to match FDD exactly.** Manuscript save-error copy → FDD's "your text is kept locally until saved" (`ManuscriptEditor.tsx:732-739`); Jazz failure copy → align to FDD "provider timeout"/"the editor" phrasing (`JazzRoom.tsx:672-688`). Update the assertions in the corresponding tests. (Low-risk copy; no logic.)
- [ ] **Gate + commit** after each sub-step or as one P2 commit: `feat(phase-6): close FDD state-row gaps — Library jazz link, Canon Ask spinner/retry, human fallbacks`.

---

## Task P3: N1–N4 fixes (Phase-5 review carry-ins)

Each is confirmed + localized. RED test reproduces the defect first.

- [ ] **N1 — `dismiss_issue` state guard** (`backend/app/routers/reviews.py:223-247`). A repeat dismiss of the same issue pushes a second `dismissed` outcome event → double-counts the Studio lifetime counter. RED: dismiss the same issue twice; assert the rule's dismissed count is 1, not 2. Fix: guard `if issue["state"] != "open": raise HTTPException(409, "…already resolved")` (mirror `generate_fix`/`accept_fix`), before mutating/emitting. GREEN.
- [ ] **N2 — `PUT /studio/models` validate-before-persist** (`backend/app/routers/studio.py:92-107`). A multi-override body persists valid entries before raising 422 on a later invalid one (half-applied). RED: PUT `{good, bad}`; assert the good override did NOT persist after the 422. Fix: validate every entry first (dry-run against `DEFAULT_MODEL_ROUTES`/managed + alias + effort), then persist all, else 422 with nothing written. GREEN.
- [ ] **N3 — voice queue decisions project-scoped** (`backend/app/routers/voice.py:179-207` → `voice_anchor_service.py:316,333,347,358`). approve/reject/retire/edit_digest act on `anchor_id` globally; a project-B anchor can be transitioned via project-A's URL. RED: create an anchor under project A, attempt approve via project B's URL; assert 404, and A's anchor unchanged. Fix: pass `project_id` into the service calls and add it to the `update_one` filter (or assert `anchor["project_id"] == project_id` after lookup → 404). GREEN.
- [ ] **N4 — ReviewRail post-await unmount guards** (`frontend/src/workspace/ReviewRail.tsx` `onDismiss` ~490-505, `onDiscuss` ~507-532). setState after `await` without `unmountedRef.current` guard, unlike the file's other handlers. RED: a test that unmounts mid-await and asserts no post-unmount setState (mirror the V7b unmount test). Fix: add `if (unmountedRef.current) return;` after each await before setState **AND guard the `finally` busy-reset** (`setDismissBusy`/`setDiscussBusy` at ~500-502/~529-531 run even after an early `return` in the try — wrap with `if (!unmountedRef.current) …`, matching whichever sibling handler already does this cleanly). GREEN.
- [ ] **Gate + commit:** one commit per fix or a grouped `fix(phase-6): N1-N4 review carry-ins (dismiss guard, models atomicity, voice scoping, ReviewRail unmount)`. Backend + vitest baselines held.

---

## Task P4: Perf pass (Done-means #2)

**Deliverable is evidence, plus a fix only if a redesign-surface violation is found.**

- [ ] **P4a — idle-chatter audit (redesign surfaces).** Confirm `/write/:id` workspace and `/studio` have zero `setInterval`/self-rescheduling polling at idle (inventory: none beyond a doc-comment; job-tray uses scoped SSE, not polling). Method: `rg "setInterval|setTimeout\\(.*fetch|usePolling" frontend/src/workspace frontend/src/studio` and a devtools/network reasoning check. Record the result. (The legacy `/projects/:id:52` poll is Deferred — note it explicitly as out-of-scope.)
- [ ] **P4b — project-open budget with Phase-3/4 data.** Against the running dev server + the audit project ("Sample Story", which has canon/jazz/voice data), measure project-open. The Phase-1 evidence summed server-response medians (~21.7ms) but predates Phase 3/4 and never took a browser wall-clock. Measure the redesign workspace's project-open network total (the ~9 parallel GETs: meta, reviews, manuscript, canon browse+queue, concept, jazz sessions, voice, versions, jobs) via curl-timed requests and/or the dev server; assert the summed/critical-path time is under the < 1s budget with Phase-3/4 data present. Record per-endpoint timings.
- [ ] **P4c — neutralize the legacy `/projects/:id` idle poll (plan-review B1; RED first).** `pages/ProjectDetail.tsx:52` `setInterval(() => fetchProject(), 3000)` runs unconditionally for the page's lifetime; novel-form projects reach it. Gate it to poll ONLY while a generation/job is active (read the component's existing generating/status state) and `clearInterval` when idle. RED test: render `ProjectDetail` with no active generation → assert `fetchProject` is NOT called on a repeating interval (use fake timers; advance 10s → at most the initial fetch); with an active generation → it polls, and stops when the generation completes. Fix accordingly. GREEN. If the component has no clean "is-generating" signal, escalate rather than hack. Commit: `perf(phase-6): gate legacy project poll to active-generation only (no idle chatter)`.
- [ ] **P4d —** if P4a/P4b surface a real redesign-surface violation, fix it (e.g., batch or defer a non-critical fetch); otherwise record PASS with evidence (evidence lands in P5); no code commit unless a fix was needed.

---

## Task P5: Phase closer

**Files:** create `docs/plans/2026-07-05-phase-6-evidence.md`.

- [ ] **P5a — the FDD state-row checklist (Done-means #1).** Produce the written table: every FDD `States.` row (Library, Manuscript, Review, Story, Jazz, Canon browse/queue/ask, History, Voice, Job-tray; note Studio has no FDD States paragraph) → empty/loading/error → PASS/PARTIAL/MISSING with `file:line` + the Phase-6 change that closed it. **The accepted bar (plan-review A5) is "row present-and-honest" — every row walked and truthfully marked — NOT "every row PASS":** honestly mark the Deferred gaps (job-tray progress string `fdd.md:76`, cancel button `fdd.md:137`) as PARTIAL/MISSING with the Deferred reference. **Independence (plan-review A4):** "checked off by someone other than the implementer" is satisfied by (i) the plan review already done, and (ii) the final whole-branch review dispatched to a FRESH subagent (not any task's implementer); `/gw-verify` is a self-run automation and does not by itself supply independence. Note in the doc that a human approver signs the final walk.
- [ ] **P5b — perf evidence (Done-means #2):** the P4 idle-chatter result + project-open timings vs the < 1s budget, with the legacy-poll Deferred note.
- [ ] **P5c — suites vs baselines** (backend 19 / vitest 24-371 / tsc 0 / eslint 0) + the Deferred-follow-ups list (job progress/cancel, rail switcher, jazz robustness, per-repair revert, prompt caching, legacy long-form UI + ConceptEditor deletion, CrewAI/JWT/story_bible backend retirement). MANUAL browser-check list (browser automation is DENIED to agents). Handoff: `/gw-verify phase-6`, then **`/code-review high`** (not ultra).
- [ ] **Commit:** `chore(phase-6): polish-pass evidence — FDD state checklist, perf, suites`.

---

## Review constraints (binding on all tasks)

- Every deletion in P0 is preceded by a whole-repo grep proving zero live importers; if any exists, STOP and report.
- P1 must not leak: assert outputs are free of "Anthropic", "Traceback", `\\`, `/app/`, `C:\\`, model ids, and raw HTTP status text at EVERY boundary (router detail + job error). Log the raw server-side.
- No behavior regressions: the sanitization must keep the correct HTTP status codes (409/404/422 stay; only the *message* is translated) and keep failed jobs visible in the tray.
- Frontend: `unmountedRef`-after-every-await house pattern (N4); no dead controls; keep every touched surface's empty/loading/error intact.
- Scope discipline: do NOT build the Deferred items; do NOT touch the legacy `/projects/:id` UI **except the single P4c idle-poll gate**; do NOT touch the CrewAI orchestrator or `auth`. Do NOT delete `ConceptEditor` (still live).
- Never stage the other-session working-tree files; never push; commit trailer exact.

## Deferred (recorded, not built this phase)
Job-tray progress string + cancel; rail one-panel switcher; jazz stale-running self-heal; round-counter starving `develop`; per-repair granular revert; prompt caching (`cache_control`); legacy long-form `/projects/:id` raw-error polish + `ConceptEditor` deletion (tied to retiring the legacy route; **NB the idle poll itself is fixed here in P4c, not deferred**); CrewAI `agents`/JWT `auth`/`story_bible`+Hindsight backend retirement; manuscript export (already Deferred, roadmap).
