# GW 3.8 Round-2 UAT — Design Spec

**Date:** 2026-07-30
**Branch base:** `gw3.8/uat-both` (currently equal to master `070e081`, which already carries PRs #39 outline + #40 papercuts)
**Source of truth for items:** `UAT Feedback GW 3-8 072626.md` (repo root)
**Wave goal:** land all 12 round-2 tester fixes on `master` before the next tester build.

## Constraints & decisions (locked)

- **PR strategy:** staged, stacked PRs by risk (each branch cut from the previous). Each PR ≤ ~400 changed lines.
- **#9 web search:** knowledge-only. The Editor suggests named exercises from its own training; no live web-search tool is wired this wave.
- **#12 scorecard target:** the `EvalDimension` taxonomy (`backend/app/models/calibration.py`), the one that already contains `craft`. NOT the legacy `DEFAULT_DIMENSIONS` fallback.
- **#12 dimension:** named **Resonance**, seeded with high-anchor calibration examples + a starter rule so it renders on the letter scorecard immediately.
- **#11 Continuity:** remove the *tab* only; leave `ContinuityDoc`, citation routing, and crosscheck plumbing intact so it is cleanly restorable.
- **Standing rule:** no dead controls; every new surface ships empty/loading/error states.

## Slice map (5 stacked PRs)

| Slice | Branch | Items | Surface | Est. lines |
|-------|--------|-------|---------|-----------|
| 1 | `gw3.8r2/1-papercuts` | 1, 3, 5, 6, 10, 11 | Frontend only | ~120 |
| 2 | `gw3.8r2/2-numbering` | 2 | Frontend (algorithm) | ~200 |
| 3 | `gw3.8r2/3-ledger-title` | 4 | Backend + frontend | ~90 |
| 4 | `gw3.8r2/4-editor-voice` | 7, 8, 9 | Backend prompt | ~60 |
| 5 | `gw3.8r2/5-scorecard` | 12 | Backend + frontend + seed | ~110 |

Each slice is cut from the prior slice's branch, merged to `master` in order after its own review.

---

## Slice 1 — Frontend papercuts (`gw3.8r2/1-papercuts`)

Pure UI. No data/logic risk.

### #3 Studio → Config
- Rename the top-nav link label `Studio` → `Config`. Route path stays `/studio` (rename label text only, not the route, to avoid touching routing + bookmarks).
- Files: `frontend/src/workspace/WorkspacePage.tsx:772` (and grep for any other visible `>Studio<` label, e.g. `StudioPage.tsx` heading / `LibraryPage.tsx`). The `data-testid="bp-studio-link"` stays.

### #1 Collapse ▾ 2× bigger
- `.gw-outline-collapse` box 16→28px; `.gw-outline-collapse-glyph` font-size 12→22px. Keep the -90deg collapsed rotation.
- File: `frontend/src/workspace/theme.css:611-620`.

### #5 Trashcan delete
- Add a second `contentEditable={false}` trailing control (a trash icon button) after the status chip; onClick → `editor.removeBlocks([block.id])`.
- The control renders on every outline item (always acts — no dead control). Confirm delete of a parent with children behaves sanely (BlockNote reparents children up; acceptable).
- Files: `frontend/src/workspace/galley/outlineSchema.tsx:92-103` (+ CSS in `theme.css`).

### #6 Drag drop-indicator
- Verify whether BlockNote 0.52's built-in side-menu drag renders a native drop-line. If yes, style it visible (color/opacity) in `theme.css`. If the build does not render one, add a minimal CSS drop indicator (a 2px `--bp-blue-ink` line) driven off BlockNote's drag state.
- Files: `frontend/src/workspace/theme.css` outline block. **Small risk:** fallback custom indicator if native is absent — verify empirically first.

### #10 Active-tab blue underline (the "missing underline" bug)
- Observed: the active galley tab (e.g. MANUSCRIPT) shows no underline; only a hover color change. A rule `.bp-galley-tab.bp-on { border-bottom-color: var(--bp-blue) }` reportedly exists but does not render.
- Root-cause first: confirm the active class actually applied to the selected tab and whether `--bp-blue` is too dark on the near-black bar. Fix: give the active tab a visible 2px bottom border in `--bp-blue-ink` (#7e9fe8 — the "3.2" blue), plus a clear active text color.
- Files: `frontend/src/workspace/galley/GalleyPane.tsx` (tab render + active class) and `theme.css:354`.

### #11 Remove Continuity tab
- Drop `'continuity'` from `TAB_ORDER` (`GalleyPane.tsx:83-90`) and its `shows('continuity')` render block (`GalleyPane.tsx:701-715`).
- **Leave intact:** the `GalleyDoc` union member, `DOC_LABELS['continuity']`, `SEARCH_SCOPE`, `ContinuityDoc.tsx`, `ContinuitySlip.tsx`, citation routing (`docLabels.ts`), and crosscheck jobs — so existing `[cite:continuity:...]` chips still resolve and the feature is restorable by re-adding the tab entry.
- Files: `frontend/src/workspace/galley/GalleyPane.tsx`.

### Slice 1 acceptance
- "Config" shows in the top nav; `/studio` still loads it.
- Collapse triangle is visibly ~2× larger and still toggles.
- A trash icon sits after the status chip on every outline line and deletes that line.
- Dragging an outline line shows a clear insertion indicator.
- The active galley tab carries a visible blue underline; switching tabs moves it.
- Continuity tab is gone; no console errors; an existing continuity citation chip still renders/resolves.

---

## Slice 2 — Outline hierarchical numbering (`gw3.8r2/2-numbering`)

**The algorithmic risk item.** Replaces the custom bullet dot with hierarchical numbers `1`, `1.1`, `1.2.1`.

### Approach
- On each editor change (reuse the existing `onChange` that already runs autosave + normalize), walk `editor.document`'s block tree and build a `Map<blockId, string>`: at each level, the sibling index (1-based) appended to the parent's number.
- Only `outlineItem` blocks are numbered (paragraphs/other blocks are skipped or normalized first by the existing `outlineNormalize.ts`).
- Expose the map to block render (React context or a ref-backed store keyed by block id). The `outlineItemSpec.render` replaces `<span class="gw-outline-bullet">` with `<span class="gw-outline-number">{n}</span>`.
- Recompute-from-tree-each-change guarantees correctness across add / delete / indent (Tab) / outdent / reorder / drag.

### Files
- `frontend/src/workspace/galley/outlineSchema.tsx` (render swap), a new `outlineNumbering.ts` (tree walk → map), `OutlineEditor.tsx` (wire the map into onChange + provider), `theme.css` (`.gw-outline-number` styling replacing `.gw-outline-bullet`).

### Acceptance
- Unit test: given a nested block tree, the numbering map yields correct `1 / 1.1 / 1.2 / 1.2.1 / 2 …` strings.
- Live: numbers stay correct through Enter (new sibling), Tab (indent), Shift-Tab (outdent), delete, and drag-reorder; collapse still works; select-to-quote (`data-pid`) still works.

---

## Slice 3 — Trace Ledger story-title column (`gw3.8r2/3-ledger-title`)

Insert story title as the **2nd column** of the ledger grid.

### Backend
- In `list_ledger` (`backend/app/routers/studio.py:286-356`), after fetching the page rows, batch-resolve the distinct `project_id`s to titles (one `find({_id: {$in: [...]}}, {title: 1})`, mirroring `_project_ids_by_title` at 181-189).
- Add `project_title` to `_META_FIELDS` (267-270) and `_metadata_row()` (278-282). Deleted/unknown project → `None`.

### Frontend
- Add `project_title: string | null` to `LedgerEntryMeta` (`frontend/src/workspace/api.ts:2052-2073`).
- Insert a "Story" column as header index 1 (`LedgerPanel.tsx:587-597`) and in row render (608-639). Null → `—`.

### Acceptance
- Ledger grid shows Story as the 2nd column; a row for a deleted project shows `—`; existing title-search filter still returns the right rows; column counts/alignment unbroken.

---

## Slice 4 — Editor behavior rework (`gw3.8r2/4-editor-voice`)

Backend prompt copy only. Edit `EDITOR_PERSONA` and the Editor task-rules tail in `backend/app/prompts/table_prompts.py:56-64` / `editor_system_prompt_split()` (266-283). Keep substrate assembly byte-identical (caching).

### #7 Directness
- Lead with the judgment. No throat-clearing, no coddling — a professional addressing a writer who wants feedback that improves the work.
- When the target (concept/manuscript/etc.) is empty or too thin to judge: say so in **one** line and stop, or ask a single specific clarifying question. Do NOT follow an "there's nothing here" with paragraphs explaining what the artifact should contain. (This is the exact regression from feedback item #7.)

### #8 Confidence
- Only assert feedback the Editor is genuinely confident in. When uncertain, ask a targeted clarifying question rather than hedging at length. Framed as behavior ("high-confidence or ask") — not a literal numeric self-calibration, which models cannot do reliably.

### #9 Exercises (knowledge-only)
- When a weakness has a well-known remedy, name a specific writing exercise from craft literature (e.g. the cutting exercise from Saunders' *A Swim in a Pond in the Rain*; Lamott's "shitty first drafts" from *Bird by Bird*) — from the model's own knowledge. No live web search this wave. Suggest sparingly, only when it actually fits the diagnosed weakness.

### Acceptance
- Re-run the item-#7 scenario (ask for feedback on an empty concept) → a one-line "there's nothing here yet — want me to react to X?" instead of an 8-paragraph essay.
- A real-content ask → direct, prioritized feedback; occasionally a fitting named exercise; clarifying questions when genuinely uncertain.
- Ledger/caching unaffected (substrate unchanged).

---

## Slice 5 — New scorecard dimension "Resonance" (`gw3.8r2/5-scorecard`)

Add a 6th `EvalDimension` and seed it so it renders.

### Definition
**Resonance** — *Does the story mean more than its events?* Whether concrete, specific detail opens onto a larger truth, and whether the ending delivers an **earned revelation** (recognition, reversal, "moment of grace") rather than a stated moral or a merely tidy resolution. Distinct from Craft (sentence execution), Voice (distinctiveness), Structure & Tension (shape), Character Agency — Resonance is embodied meaning and the final turn (grounded in O'Connor, *Mystery and Manners*: meaning embodied in concrete particulars so the story "resists paraphrase").

### Score anchors (1–10)
- **1–3:** events signify nothing beyond plot; theme (if any) is stated, not embodied.
- **4–6:** some thematic reach, but the ending only resolves; detail is literal.
- **7–8:** concrete detail carries subtext; the ending lands a genuine recognition.
- **9–10:** the final turn transfigures the whole story in retrospect; unparaphraseable.

### Code changes
- `backend/app/models/calibration.py:11-16` — add `RESONANCE = "resonance"` to `EvalDimension`.
- `backend/app/services/dimension_prompts.py` — add a full `DIMENSION_CONFIG["resonance"]` block: `name`, `criteria_summary`, `focus`, `score_anchors` (from the anchors above).
- `frontend/src/studio/RulesPanel.tsx:35-40` — add `{ value: 'resonance', label: 'Resonance' }`; extend the `CalibrationDimension` TS union in `api.ts` to include `'resonance'`.

### Seed data
Seed via the existing calibration seed path. **Calibration examples** (passage 10–500 words, dimension `resonance`, score):
- O'Connor, "A Good Man Is Hard to Find" — grandmother's final gesture to the Misfit (score ~10). Short quotation.
- Joyce, "The Dead" — closing snow passage (public domain; score ~9).
- Hemingway, "Hills Like White Elephants" — the implied-decision passage (score ~9). Short quotation.
- Homer, *Odyssey* Book 17 — Argos the dog recognizes Odysseus and dies (public-domain Butler translation; score ~9).
- Tolkien, *LOTR* — Sam sees the white star above Mordor ("the beauty of it smote his heart… the Shadow was only a small and passing thing"). Short (~60-word) quotation, fair use; score ~9.
- One **low anchor**: a deliberately flat *original* passage (no copyright), score ~3, where events resolve but signify nothing / theme is stated.

**Starter rule:** one `positive_guidance` `EditorialRule` tagged `resonance`, universal scope, e.g. "Reward endings that deliver an earned revelation embodied in concrete detail; penalize stated morals and resolutions that leave no aftertaste."

Keep all copyrighted quotations short (a few sentences each) — internal taste-calibration use.

### Acceptance
- `Resonance` appears in the RulesPanel dimension dropdown and filter.
- Backend enum + `DIMENSION_CONFIG` validate (unit test asserts every `EvalDimension` has a config entry).
- Seeded examples/rule load; the letter scorecard for a seeded project shows a **Resonance** row.

---

## Cross-cutting notes

- **Testing:** backend `pytest tests/unit` green per touched slice; frontend `npm run lint` + `tsc -b` + `test:run` + `build` green. New unit tests: numbering map (Slice 2), `EvalDimension`↔`DIMENSION_CONFIG` completeness (Slice 5).
- **Live verification per slice:** drive real keyboard input for the outline slices (the round-1 lesson: API-seeded smoke missed the paragraph-vs-outlineItem bug).
- **Review:** internal multi-agent review per slice (Fable `/code-review` is user-triggered / spend-gated). Report evidence against each slice's acceptance list.
- **Sequencing:** merge slices to `master` in order 1→5; the tester build is cut from `master` after Slice 5 merges (or after whichever slices are ready, if we ship incrementally).

## Out of scope (explicit)
- Live web search for exercises (#9) — deferred; knowledge-only this wave.
- Rewiring the legacy `DEFAULT_DIMENSIONS` fallback or the apparently-dead `parallel_evaluation.py` consumer.
- Any change to continuity/crosscheck behavior beyond hiding its tab.
- Migrating existing outline data for numbering (numbers are render-time only; nothing persisted).
