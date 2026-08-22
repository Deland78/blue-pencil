---
name: gw-verify
description: Use when verifying a Ghost Writer roadmap phase is complete — before merging a redesign/phase-N branch or opening its PR. Runs that phase's "Done means" checklist from the archived project history (private-repo only) end-to-end and reports PASS/FAIL with observed evidence per item.
---

# Ghost Writer Phase Verification

Verify the current phase's **Done means** checklist from the archived project history (private-repo only). Evidence before assertions: every item gets PASS/FAIL with the command run and output observed — never "should work". Ideally run in a *reviewing* session (Fable), not the session that implemented the phase.

## Steps

1. **Identify the phase.** Infer N from the branch name (`redesign/phase-N`) or ask. Read that phase's "Done means" section in the archived project history (private-repo only) and create one todo per item.

2. **Static gates first** (cheap, catch regressions before spinning up servers):
   - `cd backend && python -m pytest tests/unit/ -x -q` — integration tests additionally need live MongoDB
   - `cd frontend && npm run lint && npx tsc --noEmit && npm run test:run`

3. **Start servers** if any item needs runtime observation: `start-servers.bat`, or manually `cd backend && uvicorn app.main:app --reload` (port 8000) and `cd frontend && npm run dev` (Vite, port 5173). Confirm both respond before checking items off.

4. **Execute each Done-means item literally** — the roadmap phrases them as checks a third party can run. Common patterns:
   - **Streaming/SSE**: `curl -N http://localhost:8000/jobs/dev/stream-test` must show incremental chunks arriving over time, not one blob. For job events, watch the SSE endpoint while a job runs.
   - **Ledger**: query the ledger collection (see `backend/app/services/ledger.py` for the collection name) via a short pymongo script; verify the fields the item names (non-null prompt/output/tokens/cost, outcome data, model per pass).
   - **UI/DOM checks** ("grep the rendered DOM", anchor highlights, attribution tinting, no "Chapter N" labels): drive the dev server with Playwright/Chrome browser tools. Use the audit project ("Sample Story") where the item names it.
   - **Perf/budget items**: measure, don't eyeball — devtools network tab for idle polling, timestamps for "opens < 1s".
   - **Negative checks** ("server rejects it", "not in canon"): perform the forbidden action via API and confirm the rejection response.

5. **Spot-check the standing rule** on surfaces the phase touched: no dead controls; empty/loading/error states exist for each new surface.

6. **Report** a table: Done-means item → PASS/FAIL → evidence (command + what was observed). Any FAIL blocks the merge; say what's missing, don't soften it.
