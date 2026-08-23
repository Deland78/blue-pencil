# CLAUDE.md

## Project State — GW 3.x feature waves (read this first)

GW 2.0 ("writer holds the pen") and GW 3.0 (Table Read — the chat-first workspace) are complete and merged to master. Current work ships as GW 3.x feature waves, one slice per `gw3.N/<slice>` branch (e.g. `gw3.1/papercuts-and-riff`, `gw3.2/provider-hardening`).

Canonical docs, in order of authority:
- `docs/specs/` — per-wave design specs; `docs/plans/` — execution plans. A wave's plan (task list + acceptance criteria) is its acceptance test.
- `docs/RoadMap-20260822.md` — current backlog/deferred-work tracker; check here before starting anything not already covered by an active spec/plan.
- the archived project history (private-repo only), `docs/fdd.md`, `docs/ux-audit.md` — GW 2.0-era references; still authoritative for architecture intent and phase history, not for what to build next.

Standing rule for every wave: no dead controls (a rendered button always acts or doesn't render), and every new surface ships its empty/loading/error states.

**Legacy code is gone, not flagged off**: CrewAI agents, OpenRouter/langchain, editorial rubrics/personas, and the JWT auth flow were deleted in GW 3.0 Phase 6. The one remaining rollback flag is `AI_PROVIDER=cli` (subprocess provider). New work goes through the provider/job/ledger stack below.

## Architecture

- **Backend**: FastAPI (Python 3.10+) in `backend/app/` — routers, services, models, core config
- **AI provider**: Anthropic Python SDK behind `backend/app/services/provider_factory.py`. `AI_PROVIDER=sdk` (default) | `cli` (legacy rollback). Model IDs in `core/config.py` (`SDK_MODEL_OPUS/SONNET/HAIKU`)
- **Jobs**: persisted background jobs + SSE events — `services/job_service.py`, `routers/jobs.py` (prefix `/jobs`); streaming smoke test at `GET /jobs/dev/stream-test`
- **Ledger**: every AI call logged with prompt, output, model, tokens, dollars, latency, outcome — `services/ledger.py`
- **Auth**: `LOCAL_MODE=True` — single implicit local user, no login screen (JWT removed from frontend)
- **Database**: MongoDB via **sync PyMongo** — DB-touching handlers are `def`, not `async def`. 
- **Frontend**: React 19 + Vite + TypeScript in `frontend/src/`; TipTap 3 editor (anchor spike passed, FDD §7.1); vitest for tests

## Commands

- Start both servers: `start-servers.bat` (or backend `cd backend && uvicorn app.main:app --reload`, frontend `cd frontend && npm run dev`)
- Backend unit tests: `cd backend && python -m pytest tests/unit/ -x -q` (single test: `python -m pytest tests/unit/test_file.py::test_name -v`)
- Integration/e2e tests need live MongoDB (and running servers for e2e)
- Frontend: `npm run lint` / `npx tsc --noEmit` / `npm run test:run` / `npm run build` (in `frontend/`)

## Development Process

- Plan docs live in `docs/plans/`, design specs in `docs/specs/` (superpowers: brainstorm → write plan → Fable plan review → APPROVED commit → execute)
- Scope each design to one mergeable PR (target ≤ ~400 changed lines). If a design needs tiers, a component table, or a Part A/Part B split to organize itself, those are PR boundaries — decompose into a sequence of stacked designs (branch N+1 cut from branch N) before writing the plan. Build-then-remove work is always two PRs: the build merges and proves itself before removal starts.
- Stopping mid-plan at a good PR boundary and running finishing-a-development-branch early is encouraged — don't wait for the full task list.
- TDD; commit per plan task; one slice per `gw3.N/<slice>` branch — don't mix slices on a branch
- End of wave: run `/gw-verify` against the wave's Done-means/acceptance list with evidence, then PR → Fable code review before merge

## Model Policy

| Work | Model |
|---|---|
| Implementation sessions | Opus 4.8 |
| Plan review + PR/code review | Fable — `/code-review high`; use `/code-review ultra <PR#>` for waves touching attribution write rules or streaming |
| Explore / search / verification subagents | Sonnet 5 — pass `model: "sonnet"` on Agent calls; put `model: sonnet` in frontmatter of any project agent whose job is exploration or check-running |
| Well-specified mechanical subagent tasks (migration scripts, test scaffolding, boilerplate) | Sonnet 5, case by case — only when the plan doc fully specifies the task |
| Review or planning agents | Never downgrade — let them inherit the session model (Opus/Fable). Silent-failure work is where model strength pays for itself |

### GW 3.0 orchestration structure (user decision 2026-07-10)

Fable (main session) = Product Manager / Advisor / Reviewer — sets briefs, reviews the
Orchestrator's work, never delegates its own review. The `gw3-orchestrator` project agent is
designed to execute design/build/test briefs (Opus 4.8 @ xhigh) by delegating to ≤8 parallel
subagents, choosing opus/sonnet/haiku per task by its own judgment, and reviewing 100% of
subagent output before reporting back with evidence. Chain: Fable reviews Orchestrator;
Orchestrator reviews workers.

**Status:** not yet scaffolded — create `.claude/agents/gw3-orchestrator.md` before relying on
this delegation pattern.

## Code Style

- Python: snake_case, type hints, Pydantic models for validation; tests in `backend/tests/`
- TypeScript/React: ES modules, functional components, strict types, ESLint enforced
- Frontend UI work: invoke the `frontend-design` skill — UI is creative/aesthetic work, not mechanical code
- Never commit secrets; use `.env` files (already in `.gitignore`)
