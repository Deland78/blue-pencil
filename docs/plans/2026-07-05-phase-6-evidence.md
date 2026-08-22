# Phase 6 — Polish Pass: Done-Means Evidence

**Date:** 2026-07-05
**Branch:** `redesign/phase-6` (plan `2026-07-05-phase-6-polish.md`, APPROVED `690bad3`)
**Execution commits:** `60ca9da` (P0 dead code) · `71932a7`+`7ca3076` (P1 error sanitization) · `f1eba2e`+`7df73f0` (P2 state gaps) · `c9719b1` (P3 N1–N4) · `1ce52ec` (P4c legacy poll gate).
**Verifier note:** the independent walk of Done-means #1 is supplied by the plan review + the final whole-branch review (fresh subagent, not the task implementers); this doc is the artifact they check.

---

## Done-means #1 — FDD state-row checklist (every surface's empty/loading/error)

Bar (per plan A5): **every row walked and honestly marked** — not "every row PASS." Deferred rows are marked PARTIAL/MISSING with the reason.

| Surface | Empty | Loading | Error | Notes |
|---|---|---|---|---|
| **Library** (`LibraryPage.tsx`) | **PASS** | PASS | **PASS** | Empty now has the FDD "or open the Jazz room" secondary link creating a scratch `short_story` (P2a, `bp-lib-empty-jazz`). Error message humanized — no raw "status N" (P2c). Loading skeleton `bp-lib-skeleton`. |
| **Manuscript editor** (`ManuscriptEditor.tsx`) | PASS | PASS | **PASS** | Save-error banner now carries the FDD guarantee "your text is kept locally until saved" (P2d). |
| **Review rail** (`ReviewRail.tsx`, `JobTray.tsx`) | PASS | **PARTIAL** | PASS | Rail letter-skeleton + job-tray present. The FDD's live progress string ("pass 2/3 · $0.41 so far", fdd.md:76) has **no backend emitter** — DEFERRED (needs a new SSE progress producer; feature, not polish). Error retry reuses inputs. |
| **Story rail** (`StoryRail.tsx`) | PASS | PASS | PASS | Two-button empty; per-beat busy/error. |
| **Jazz room** (`JazzRoom.tsx`) | PASS | PASS | **PASS** | Failure copy aligned to FDD "provider timeout / the editor" (P2d); resume button. |
| **Canon — Browse** (`CanonRail.tsx`) | PASS | PASS | PASS | |
| **Canon — Queue** | PASS | PASS | PASS | Near-verbatim FDD empty copy. |
| **Canon — Ask** | PASS | **PASS** | **PASS** | Loading now shows a visible spinner `bp-ask-spinner` (was text-only); error now has a retry button `bp-ask-retry` (P2b). |
| **History rail** (`HistoryRail.tsx`) | PASS | PASS | PASS | Diff-failure fallback present. |
| **Voice rail** (`VoiceRail.tsx`) | PASS | PASS | PASS | Loading/error not FDD-required but implemented. |
| **Job tray** (cross-cutting) | PASS | n/a | PASS | Persisted reconstruction on mount; failed jobs stay visible with **sanitized** error (P1). **Cancel button MISSING** (fdd.md:137) — DEFERRED (needs cooperative job cancellation; feature). Progress string DEFERRED (as Review loading). |
| **Studio** (Rules/Models/Ledger) | PASS | PASS | PASS | FDD §2.10 has no explicit States paragraph; all three panels ship the full triad anyway (Phase-5). |

**Deferred state rows (honest, not PASS):** job-tray live progress string + cancel button — both feature work (SSE progress producer, cancellation semantics), recorded in the plan's Deferred list.

---

## Done-means #2 — perf: no idle chatter + project open < 1s with Phase-3/4 data

**P4a — idle network chatter (redesign surfaces): PASS.** `grep -rE "setInterval|usePolling|useInterval|setTimeout\(.*fetch"` over `frontend/src/workspace` + `frontend/src/studio` → the ONLY hit is a doc-comment in `JobTray.tsx` explaining it does NOT poll (job tray uses an initial GET + scoped SSE). No interval/polling on any redesign surface.

**Legacy `/projects/:id` poll — gated (P4c).** The one real `setInterval(fetchProject, 3000)` (reachable by novel-form projects) now runs ONLY while a generation is active (`generating` state) and `clearInterval`s at idle. RED (idle fired 4× over 10s) → GREEN (idle fires 1×, the mount fetch). A second test proves it polls while generating, then stops.

**P4b — project-open budget with Phase-3/4 data: PASS.** Measured the workspace's project-open GETs against **Sample Story** (`69c6a68b…`, **182 canon facts** — Phase-3 data present), fresh backend on `127.0.0.1:8001`:

| Endpoint | HTTP | ms |
|---|---|---|
| `/projects/{id}` | 200 | 19.2 |
| `/manuscript` | 200 | 10.1 |
| `/manuscript/versions` | 200 | 8.7 |
| `/reviews` | 200 | 9.6 |
| `/canon` | 200 | 13.9 |
| `/canon/queue` | 200 | 10.3 |
| `/story/concept` | 200 | 9.1 |
| `/jazz` | 200 | 7.9 |
| `/voice` | 200 | 10.7 |
| `/jobs?project_id={id}` | 200 | 6.0 |

**Sum 105.5 ms · parallel critical-path (max) 19.2 ms — well under the 1000 ms budget.** All ten workspace GETs 200. Caveat (same as Phase-1 evidence): this is summed server-response time, not a browser wall-clock/Lighthouse trace; the workspace fires these from independent mount effects (parallel), so the real critical path ≈ the max. (Measuring via Windows `localhost` inflated every request by a uniform ~210 ms — the IPv6-fallback curl artifact; `127.0.0.1` gives the true numbers above.)

---

## Suites vs. baselines

| Gate | Baseline (Phase-5 close) | Observed (Phase-6) | Result |
|---|---|---|---|
| Backend unit (`pytest tests/unit -q`) | 19 legacy failed / 1552 passed | **19 failed / 1567 passed** (+15 new Phase-6 tests) | PASS — 0 new failures |
| Frontend vitest | 24 legacy failed / 371 passed | **24 failed / 384 passed** (+13 new) | PASS — 0 new failures |
| tsc (`--noEmit`) | 0 | **0** | PASS |
| ESLint | 0 new (3 legacy) | **0 new** | PASS — 3 pre-existing legacy errors remain (`GenerationTimer.tsx:37`, `ProjectDetail.tsx:213` SidebarStats, `OutlineTab.tsx:11`), all in untouched legacy files/lines; P4c edited `ProjectDetail.tsx:52-63`, far from `:213` |

Backend/vitest legacy failures are the same pre-existing files (CrewAI/orchestrator/concept on backend; `ConceptEditor`/`ContentActionBar`/`ProjectInfoTab`/`formatters` on frontend) — none in Phase-6-touched files.

---

## Findings surfaced during Phase 6 (recorded; NOT fixed here)

1. **`GET /projects` list 500s on a malformed legacy doc (robustness gap, kill-list-adjacent).** One legacy scratch project (`Phase-3 Scratch (Corin)`, `6a4a1432…`) has `concepts.0.core_concept` stored as a **string** where the `Project` model expects a dict, so the whole list endpoint raises a Pydantic `response_model` validation error → **500 with a raw validation detail**. The redesign `LibraryPage` lists via this endpoint, so on a DB containing such a doc the Library shows an error (its error state IS present and, post-P2c, humanizes a *detail-less* failure — but this 500 *has* a detail, so the raw Pydantic string could surface). Root cause is malformed dev-DB test data (116 test projects accumulated); a clean/prod DB won't hit it. **Recommended follow-up:** make the list serialization resilient (skip-and-log a bad doc, or widen the model) — deliberately NOT done here: outside the approved polish scope, and it overlaps the other-session's uncommitted `project.py` model edits. Note the `story_arc: Optional[dict|str]` widening already in that session's working tree is the same class of legacy-shape fix.

---

2. **`approval_service.py:225` stores raw `str(exc)` in a `concept.approve.continuity.failed` audit event (pre-existing, NOT a current UI leak).** The concept-approve HTTP response surfaces only a boolean `extraction_failed`, not the raw string, so nothing renders it today — but a future surface that displays event error fields verbatim would leak it. Not in the Phase-6 diff; flagged for the deferred legacy/canon-retirement backlog (same class as the P1 boundaries, one level deeper).

## Final review verdict
Whole-branch review of `cbbca9f..HEAD` (fresh subagent — the independent Done-means #1 walk): **READY FOR MERGE.** No merge-blockers; both Done-means confirmed against the code (not just this doc); P0 deletions proven safe (tsc 0), P1 leak-closure complete on redesign surfaces, N3 isolation airtight, no `git add -A` residue. Advisories were doc-accuracy (the ESLint count above, now corrected) + the two pre-existing/deferred items (finding #1 above and approval_service).

## Deferred (recorded, not built — per plan §Deferred)
Job-tray progress string + cancel; rail one-panel switcher; jazz stale-running self-heal; round-counter starving `develop`; per-repair granular revert; prompt caching (`cache_control`); legacy `/projects/:id` **raw-error** polish + `ConceptEditor` deletion (idle poll itself was fixed in P4c) + full legacy-UI/CrewAI/JWT/`story_bible` retirement; the projects-list resilience finding above; manuscript export (already Deferred, roadmap).

## MANUAL browser-check list (agent browser automation DENIED — orchestrator/user runs these)
1. Library empty state shows "Start a project" AND the "open the Jazz room" link; clicking the link creates a project and lands in the workspace.
2. Trigger a review/canon/jazz provider failure → the surfaced message is a human sentence (no "Anthropic SDK error", path, or traceback).
3. Canon Ask: a query shows a spinner; an Ask failure shows a retry button that re-asks.
4. Manuscript save failure → banner reads "…kept locally until saved"; Jazz failure → "provider timeout / the editor…".
5. Open a `novel`-form project (legacy `/projects/:id`): at idle, DevTools Network shows NO recurring 3s project GET; during a generation it refreshes, then stops when done.
6. `/calibration` redirects to `/studio` (Phase-5 V9; re-confirm nothing regressed after the dead-code deletion).

## Handoff
`/gw-verify phase-6`, then **`/code-review high`** (Phase 6 is NOT a named ultra phase). Repo blocker unchanged: `concept_utils.py` is now committed on this lineage (`cbbca9f`), so a clean checkout imports; the remaining other-session working-tree files (`project.py`, `requirements.txt`, seed scripts, `config/skills/`, CLI-provider md) were never staged by any Phase-6 commit.

---

## Re-verification 2026-07-07 (post-UAT commits) — DE session

Five UAT fixes landed after the 2026-07-05 verdict (`3d90ef7..05cc6fa`): `/projects` malformed-doc skip; Job Tray auto-clear + dismiss; ErrorBoundary; typeless-job label guard; Job Tray collapsible drawer. Re-ran the phase's Done-means + a standing-rule spot-check of the new/changed surfaces (`/gw-verify phase-6`).

**Static gates** (working tree; other-session WIP present but inert to the Phase-6 verdict):

| Gate | Result | vs 07-05 evidence |
|---|---|---|
| Backend unit (`pytest tests/unit -q`) | **19 failed / 1569 passed** | +2 passed, **0 new failures** — all 19 legacy (CrewAI/orchestrator/concept/CLI-provider) |
| tsc (`--noEmit`) | **0** | unchanged |
| ESLint | **3 errors** | unchanged — all legacy (`GenerationTimer.tsx:37`, `ProjectDetail.tsx:213`, `OutlineTab.tsx:11`) |
| Vitest | **24 failed / 391 passed** | +7 passed, **0 new failures** — all 24 in the 4 legacy files (`ProjectInfoTab`/`formatters`/`ContentActionBar`/`ConceptEditor`) |
| `test_projects_list_resilience` + `test_document_service` | **18 passed** | new — confirms finding #1 fix |

**Done-means #1 (FDD state rows): PASS.** The 07-05 walk stands; the post-verdict surfaces carry their states with no dead controls (verified by code read + tests): Job Tray drawer — quiet-idle / error+retry / live dismiss + collapse toggle / defensive typeless label / auto-clear succeeded jobs; ErrorBoundary — plain-words fallback + working "Try again", isolates one rail from blanking the app. **Finding #1 (GET `/projects` 500 on a malformed legacy doc) is now CLOSED** — the skip is per-document (`projects.py:106–119`) and covered by `test_projects_list_resilience.py`.

**Done-means #2 (perf): PASS.** Idle-polling grep of `frontend/src/workspace` + `frontend/src/studio` → only the JobTray doc-comment, no `setInterval` (UAT commits added no polling; Job Tray remains SSE-only). Project-open budget unchanged: the UAT commits are FE-only except the `/projects` hardening (adds robustness, not latency), so the 07-05 measurement (105.5 ms sum / 19.2 ms critical path vs Sample Story, 182 facts) stands. Not re-measured live — a dirty-tree run wouldn't reflect the merge state and the timed endpoints are untouched.

**Verdict: Done-means 2/2 PASS — READY FOR MERGE holds after the UAT commits.** Independent pre-merge check remains **`/code-review high`** (Phase 6 is NOT a named ultra phase). Keep the other-session working-tree files (`project.py`, `config/skills/`, seed scripts, `requirements.txt`, cli-provider md, `.claude/settings.json`) OUT of the merge — never staged by any Phase-6 commit. Two UAT findings surfaced this session (History restore discoverability; manuscript autosave data-safety) are backlog, recorded in `2026-07-07-uat-findings.md` + roadmap Deferred — NOT merge blockers.
