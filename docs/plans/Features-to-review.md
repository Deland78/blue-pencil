# Features to review

Generated 2026-08-22 while triaging `docs/plans/` for archival. 52 of 56 plan
files were fully shipped (some had stale unchecked checkboxes despite the
phase actually merging — verified against `CLAUDE.md`, project memory, and
live grep of the current codebase) and moved to the archived project history (private-repo only).

The items below are genuinely unresolved — either never built, or explicitly
deferred and never picked up by any later wave. Each links back to the plan
file it came from. Mark your call in the last column: **K**eep (do it),
**T**rash (drop it), **D**elay (real, but not now).

| # | Feature | Source plan | Why it's still open | My recommendation | Your mark |
|---|---|---|---|---|---|
| 1 | Job Tray: live progress string on a running job (e.g. "pass 2/3 · $0.41 so far") | `docs/plans/2026-07-05-phase-6-polish.md`, evidence in `docs/plans/2026-07-05-phase-6-evidence.md` | Explicitly deferred at Phase 6 as "feature, not polish — needs a new SSE progress producer." No later wave (3.1–3.8r2) built it; `frontend/src/workspace/JobTray.tsx` has no progress-string rendering today. | **Delay** — real nice-to-have, meaningful backend plumbing (a new progress-event producer), no evidence users are currently confused by its absence. | (K ) |
| 2 | Job Tray: Cancel button for a running job | same as above | Same deferral, same reason: "needs cooperative job cancellation." Confirmed absent today — `JobTray.tsx` only has Retry/Dismiss, `job_service.py`'s `TERMINAL_STATES` includes `"canceled"` as a value but nothing ever sets it. | **Delay** — genuine feature (cancellation semantics across every job type is real scope), but no record of users being stuck waiting on an uncancelable job. | (K ) |
| 3 | Canon: `rejection_reason` field has no UI surface | `docs/plans/2026-07-04-canon-system.md` | Phase 3 (July) noted the field is "write-only (no UI surface yet)." Confirmed still true — no `rejection_reason` reference anywhere in `frontend/src`, even after the Canon Book UI was rebuilt in GW 3.4. | **Keep** — small, contained addition (show why a fact was rejected in the Canon Book row); canon rejection is a core workflow and this is low-effort, real value. | (T ) |
| 4 | Canon Book: no max-height/collapse on the fact-browse section | `docs/plans/2026-07-04-canon-system.md` | Phase 3 noted a few-hundred-fact canon would "dominate the rail column" without a cap. `CanonBookDoc.tsx` has no `max-height`/collapse of its own today — it relies on the shared `GalleyPane` scroll wrapper (`bp-ms-scroll`), which may or may not be sufficient at real data volumes (GD has ~170 facts). Grep can't settle this — needs eyes on the actual rendered panel with a full canon loaded. | **Delay** — verify with real data first; only build a cap/collapse if it's actually cramped in practice. | (D ) |
| 5 | Canon Book: citation-chip scroll behavior never manually verified | `docs/plans/2026-07-04-canon-system.md` | Phase 3 flagged this as untestable by the automated suite (jsdom can't verify real scroll) and asked the phase-closer to do a manual browser check — no record that check ever happened. | **Delay** — low stakes, cheap to check next time someone's in the Canon Book UI; not worth a dedicated pass on its own. | (T ) |
| 6 | Dead code: `ContinuityDoc.tsx` + `fetchLatestReport`/`ExpandResult` (`api.ts`) + the `shows('continuity')` branch in `GalleyPane.tsx` | `docs/plans/2026-08-04-oss-prep-slice2-deadcode.md` | Confirmed genuinely dead (no production caller) but explicitly left in place — removal is entangled with the `GalleyDoc` doc-kind union used across selection/citation/galley switching, so it's "a distinct dead-UI-surface change with real regression surface," not a quick delete. | **Trash** (the dead code, once split out) — schedule its removal as its own small, focused PR rather than leaving it as permanent debt. | (K ) Curr |

AI Action:  Create a new RoadMap-20260822.mp file and incude the above Keep and Delay item.  Aso include any unimplemented items from C:\Users\david\PyProjects\Ghost-Writer\docs\roadmap.md then rename to OLD-Roadmap and move to docs\plans\archived-plans


--- Items/actions below are accepted as described.

## Verified resolved, not carried forward (FYI)

One more item surfaced by the original triage of `2026-07-04-canon-system.md`
was checked against current code and found already fixed: the "rejected fact
while a superseding edit is still queued" dead-end. `backend/app/routers/canon.py`
now has `_supersede_blocked_reason` handling exactly this case (409 with a
named reason, not a silent stall). No action needed.

## Judgment calls made while archiving (not blocking, FYI)

A few older March-2026 plans (pre-GW2.0-redesign era) describe features that
were built at the time and later fully superseded or retired by the GW 3.0
legacy-retirement pass — Hindsight memory (built in
`2026-03-18-hindsight-memory-replacement.md`, later fully excised in GW 3.7),
concept distillation (built, then simplified away per later notes), and the
old CrewAI-era "Approval Decision Records" concept (never built under that
name; today's equivalent is the Trace Ledger's dismiss-with-reason +
categorization flow). These were archived as complete-for-archival-purposes
rather than flagged here, since the underlying need either no longer exists
or is already met by a different, later-built mechanism. Say the word if you
want any of those pulled back out for a closer look.
