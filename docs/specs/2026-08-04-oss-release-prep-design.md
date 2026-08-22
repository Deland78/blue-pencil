# Ghost Writer — Open-Source Release Prep — Design Spec

**Date:** 2026-08-04
**Status:** APPROVED (user delegated full automation 2026-08-04, after brainstorm + audit)
**Origin:** User wants to make the private `Deland78/Ghost-Writer` repo **public** — a clone-and-customize showcase that a stranger would want to fork and adapt. Two intertwined goals: (a) legibility for outsiders, (b) aggressive cleanup of accreted cruft and confirmed-unwanted legacy.

## Locked decisions (from brainstorm)

| Decision | Choice | Consequence |
|---|---|---|
| Publish model | **Separate clean public repo** from a single-commit snapshot | Private repo untouched (full history). **Git history never travels** → the 2 leaked OpenRouter keys, the author email on all 996 commits, and informal commit messages need **no scrubbing**. Only the working **tree** must be clean. History surgery is off the table. |
| License | **MIT** | `LICENSE` added (2026, David Eland). |
| Expand-beat | **Retire** | Delete the feature + its now-orphaned deps; keep whatever the continuity gate still serves (canon crosscheck). |
| Scope | **Clean + release + polish** | Includes `npm audit` HIGH fix, dead-string cleanup, doc tone-scrub — not just the minimum. |

## Standing rules (unchanged from every GW wave)

- No dead controls; every new/kept surface has empty/loading/error states.
- Kill-list: no raw provider errors, no `window.confirm`, no server file paths in toasts.
- Colorblind-safe ink (no hue-only meaning) — inherited, not re-litigated here.
- TDD; commit per plan task; **each slice is its own PR; nothing is merged** (user reviews/merges bottom-up after their own UAT).
- Gates per slice: backend `pytest` green; frontend `lint` / `tsc --noEmit` / `test:run` / `build` green.

## The key simplification

Because only a **snapshot of the cleaned tree** becomes the public repo, this is not a history-rewrite project. It is a **tree-cleanliness** project plus a **publish mechanism**. That makes the risky, irreversible part (history surgery) unnecessary and lets every slice below stay a normal, reversible PR until the final human publish click.

## Decomposition — 4 stacked PRs

Nothing merges, so slices stack: each branch is cut from the previous. The user merges the stack bottom-up after UAT. Branch prefix `oss-prep/`.

### Slice 1 — Purge personal data & cruft  (`oss-prep/1-purge` off `master`)

Delete-only; no behavior change. Removes the two highest-severity release blockers (real prose leak) plus repo noise.

- **Delete `prototype/` and `prototype-chat/`** — both contain verbatim manuscript prose from the maintainer's real short story (characters + plot) in their `data.js`/README/HTML. Highest-priority personal-data removal. They are orphaned demo dirs, not wired to the app.
- **Delete stray top-level working-note markdown:** `REVISION_SUMMARY.md`, `IMPLEMENTATION_SUMMARY.md`, `DELIVERABLES.md`, `DATETIME_STANDARDIZATION.md`, `EDITOR_PERSONA_QUICK_REFERENCE.md`, `LLM_TEMPERATURE_CONFIGURATION_REVIEW.md`, `Requirements-User-Edit-Features-COMPLETE.md`, `REVIEW_FIXES_PLAN.md`. (All describe long-deleted CrewAI-era work.)
- **Delete `backend/scratch/`** (gw32 live-check throwaways), **`backend/tools/`** (empty but `__init__.py`), **`backend/fixture_diag.py` / `backend/playwright_diag.py` / `playwright_diag.log`**.
- **Delete orphaned skill config** `backend/app/config/skills/character_critique.md` + `character_critique_evaluator.md` (zero Python references).
- **Delete tracked test screenshots** `backend/tests/e2e/screenshots/*.png` (47 files) + `e2e_generated_content_*.md`.
- **Delete stray root `package.json` + `package-lock.json`** (not the frontend; a stray root `npm install`). Verify nothing references them first.
- **Genericize personal identifiers in tests:** `backend/tests/unit/test_local_mode.py` (`deland78` → `local`/`testuser`); rename the real project title in `backend/tests/unit/test_documents_export.py` to a neutral fixture ("Sample Story"). The `Mina Park` fixture name in canon tests carries invented (non-real) facts — low sensitivity; rename opportunistically where cheap, not required.
- **Untracked** `"UAT Feedback GW 3-8 072626.md"` at root — remove locally so it never gets swept into a future `git add`.

**Acceptance:** `git grep -i "sample story"` returns only intentional/neutralized hits; no prototype dir remains; `git ls-files | wc -l` drops materially; backend + frontend gates green (deletions must not break imports/tests).

### Slice 2 — Retire expand-beat + dead-code polish  (`oss-prep/2-deadcode` off slice 1)

- **Retire expand-beat** — first, trace callers of the continuity gate. `continuity_gate.run_gate` is (per audit) also used by canon crosscheck → **keep it**. Delete only what is expand-only:
  - `backend/app/services/story_expand.py`
  - the `POST /story/.../beats/{id}/expand` route + any revert route in `routers/story.py`
  - `expandBeat` in `frontend/src/workspace/api.ts` (unwired — no `.tsx` caller)
  - `jazz_writer_system_prompt` + `expand_beat_prompt` in `services/prompts.py` **iff** no other caller
  - `job_service.gate_and_attach` **iff** expand-only (keep if crosscheck or review uses it)
  - `test_story_expand.py`, expand cases in `test_story_router.py`
  - Add/extend the legacy-removal guard (`test_legacy_removed.py`) to assert the expand route 404s and the module is gone.
- **`tracing.py`** — remove the dead `"openrouter_api_key"` entry from the redaction tuple (the setting no longer exists).
- **`npm audit` HIGH fix** — `cd frontend && npm audit fix` (avoid `--force`/breaking majors unless required); re-run lint/tsc/test/build. If a fix needs a breaking bump, stop and note it rather than force it.

**Acceptance:** `grep -ri "expand.beat\|expandBeat\|story_expand\|jazz_writer" backend/app frontend/src` returns zero live refs; continuity gate still imports and its remaining caller(s) pass; `npm audit` HIGH count is 0 (or documented residual); all gates green; expand route returns 404 (guard test).

### Slice 3 — Public-facing docs  (`oss-prep/3-docs` off slice 2)

Creative/writing work (invoke writing-clearly craft; outsider is the reader).

- **Rewrite `README.md`** — the current one describes CrewAI + OpenRouter (deleted in GW 3.0 P6). New README: what Ghost Writer is (a local-first AI writing workspace — the "Table Read"), the real architecture (FastAPI + Anthropic SDK + MongoDB + React/Vite/TipTap), a **clone-and-run quickstart** (prereqs, `.env` from `.env.example`, `setup`/`start-servers`, first-run), a short feature tour, screenshots, license line. No internal process/model-policy.
- **Add `LICENSE`** — MIT (user to confirm the copyright holder string).
- **Add `CONTRIBUTING.md`** — light: how to run tests/gates, PR expectations, the fact that it's a personal project shared as-is.
- **Honest roadmap** — either trim the archived project history (private-repo only) to a current-state "where this is" section or add a short `docs/STATUS.md`; the append-only historical roadmap can stay under `docs/` as history but must not be the front door.
- **`GEMINI.md`** — delete (stale CrewAI description + unfinished placeholder template).
- **`CLAUDE.md`** — decision: keep (accurate; many OSS repos keep it) but consider a one-line note that it's the AI-assistant playbook. Default: keep as-is; it's honest and interesting for a clone-and-customize audience.
- **`frontend/README.md`** — replace the untouched Vite boilerplate with a one-paragraph pointer to the root README.
- **Screenshots** — capture 2–3 real product screenshots (Table Read / outline / canon) for the README from the running app.

**Acceptance:** a fresh reader can follow the README quickstart conceptually end-to-end; `grep -ri "crewai\|openrouter" README.md` is zero; LICENSE + CONTRIBUTING exist; no stray CrewAI claims in front-door docs.

### Slice 4 — Publish-prep (prepared, NOT executed)  (`oss-prep/4-publish-prep` off slice 3)

- **`scripts/publish-public-snapshot.sh`** (or `.ps1` + `.sh`) — documented procedure that, when the user runs it: creates a fresh temp dir, copies the cleaned tree (respecting `.gitignore`, excluding `.git/`), `git init`, single commit "Initial public release", creates the public repo (`gh repo create --public`), pushes. Guarded so it does nothing destructive on its own.
- **`docs/PUBLISH.md`** — the human runbook: rotate the two OpenRouter keys first, run the script, verify the public repo shows one commit and no `.env`/prose/personal data, set repo description/topics.
- **Dry run** — execute the snapshot into the scratch dir only (no `gh` create, no push), and `git log`/`git grep` the dry-run tree to prove: 1 commit, no secrets, no `prototype/`, no personal prose, no stray cruft. Capture evidence in the PR.

**Acceptance:** dry-run snapshot is provably clean (evidence in PR); no public repo created; no push performed; the script's create/push steps are clearly gated behind an explicit flag/confirmation the user must supply.

## Testing & UAT

- Per slice: the gates above + a targeted internal multi-agent review (substitutes for the un-self-triggerable `/code-review`).
- After the stack is built (on the slice-4 branch = cleanest tree): **full E2E UAT** — restart servers, drive the app via browser through core flows (open a project, Table Read chat turn, outline, canon, history/restore), confirm **zero console errors** and that expand-beat's removal broke nothing user-visible. Fix any bug found before declaring done.

## Out of scope / user actions

- Rotate/revoke the two leaked OpenRouter keys at openrouter.ai (user).
- The actual public publish click (user, after their UAT).
- History rewrite (unnecessary under the separate-repo model).
- Feature work (e.g. wiring a real expand-beat UI — retired instead), the deferred backlog (archive stories, DOCX export, etc.).

## Done means

All four PRs open (unmerged) on `Deland78/Ghost-Writer`; every gate green on each; the tree contains no personal creative prose, no confirmed-unwanted legacy, no cruft; front-door docs are honest and outsider-ready; the publish mechanism is dry-run-proven and waiting on the user; my full E2E UAT is clean. Ready for the user's own UAT with an expectation of zero findings.
