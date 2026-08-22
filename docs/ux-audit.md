# Blue Pencil — UX Audit

**Date:** 2026-07-03
**Method:** Read of the original PRD and functional design docs (since retired), `docs/specs/2026-03-31-jazz-driven-concept-pipeline-design.md`, full read of frontend source, and a live click-through of the running app against a copy of the richest real project ("Sample Story 3-27 Agent Team": 7 concepts, 2 outlines, 4 chapter drafts, 182 story-bible items). Research inputs from `docs/research/fiction-writer-ai-research.md`. User decisions from earlier redesign-scoping notes.

**Framing note:** The app is partially built relative to its own plan. Some gaps are deliberate scope cuts, not oversights; where I can tell the difference I say so. The overall verdict is that the *AI pipeline is ahead of the UI*: the backend produces genuinely differentiated editorial machinery (jazz dialogue, taste calibration, evidence-backed critique) that the frontend then buries, blocks, or renders raw.

---

## 1. Executive Summary

Blue Pencil's product goal is "AI as coach, editor, and cowriter." Today's build inverts that: **the AI holds the pen and the writer holds a form.** The writer's job in the current UI is to fill in project metadata, press Generate, wait behind a blocking overlay, scroll a wall of feedback, and choose between Approve and Regenerate. The three most valuable assets in the system — the evidence-backed critique, the writer↔editor jazz dialogue, and the calibration/taste system — are respectively unanchored, ephemeral, and invisible in the writing flow.

The user's own usage confirms the mismatch: they paste in parts of finished stories to get feedback and see rewrites; brainstorming is sometimes great; AI prose "sounds like AI" and makes continuity mistakes. That is a *coach/editor* usage pattern running against a *generator* UI.

Top-line problems, in priority order:

1. There is no manuscript. Prose is read-only in the app; "Edit" and "Export" buttons are dead; no inline editing, no anchored feedback, no version history beyond single undo.
2. Feedback is a wall, not a conversation. 26 strengths + 18 issues in one flat list, unanchored, with only whole-document actions.
3. Generation is a modal event, not a background collaboration. Full-screen overlay; jazz transcript evaporates on refresh.
4. Continuity memory is unusable. 182 raw JSON blobs in textareas; no search, grouping, provenance, or review of AI-proposed canon changes.
5. Short stories are shoehorned into novel scaffolding. Story drafts stored as "Chapters 1–4"; evaluators critique outlines as prose.

---

## 2. Gap Analysis — Spec vs. Built

### 2.1 Original PRD vs. built

| PRD requirement | Status | Notes |
|---|---|---|
| "Satisfied?" Likert rating on every generated text, logged, cleared on regeneration | **Built as component, never wired** | `SatisfactionRating.tsx` exists; no page imports it. Feedback log concept absent from UI. |
| "\<agent name\> working" flashing indicator | **Built as component, never wired** | `AgentStatusPill.tsx` orphaned. Instead: anonymous full-screen timer overlay ("AI is working on your story"). |
| Scenes: 3–4 scene outlines per chapter, editable | **Partially built** | Scenes exist inside outline JSON and render as text; not individually editable/regenerable. |
| QA multi-agent sidecar before finalization | **Superseded** | Replaced by parallel dimension evaluation (deliberate; Phase 2 plan). Not a gap. |
| Story bible editable by user | **Built, but hostile** | Flat JSON-blob textareas; see §3.4. |
| Activity visibility / status for long multi-agent flows | **Regressed** | One timer + label; no per-stage progress, no stream, no post-hoc trace in UI (trace reviewer exists only as a separate tool on port 8877). |
| Character profiles editable by user and agents | **Partially built** | Editable inside ConceptEditor as text fields; no character-centric view. |
| Feedback log (editor recommendations accumulate, writer reviews) | **Not built in UI** | Reviews render per-artifact; no cross-artifact log. Backend keeps `editorial_notes`/lessons. |
| Export ePub/Docx | **Deliberately out of scope in PRD** — but a dead "Export" button ships anyway | Worse than absent: a control that does nothing (see H-9). |
| OpenRouter multi-model with per-agent model assignment | **Superseded** | Migrated to Claude CLI provider (2026-03-20 plan). Deliberate. The user is now open to revisiting (redesign-questions #17). |

### 2.2 Jazz pipeline spec (2026-03-31) vs. built frontend

The backend implements the new pipeline (always-on jazz, freeform `story_arc` string, simplified stakes, 3-call concept). The frontend was only partially updated:

| Spec change | Frontend status |
|---|---|
| `story_arc` becomes freeform string | **UI still renders 4-act boxes.** `ConceptReview.tsx` renders "Story Arc (3-Act Structure)" with act_1/act_2a/act_2b/act_3 cards; `normalizeStoryArc` in `types.ts` shims the new string back into the old shape. Empty state (`OverviewTab.tsx`) still advertises "Story Arc (3-Act Structure)" placeholders. The UI re-imposes exactly the Hollywood spine the spec abolished. |
| `StakesRung` simplified to `{level, description}` | **UI still renders success/failure split** with hardcoded personal/relational/societal color coding. |
| `plot` removed from model | **UI still renders a "Plot Structure" section** when present on old documents. |
| Jazz transcript persisted to MongoDB | **UI shows transcript only from in-memory response state** — lost on refresh, tab switch, or if you weren't the one who triggered generation. The most coach-like artifact in the product is its most ephemeral. |
| Pitch steering | Pick / regenerate / reject only. (Matches spec; user now wants steering — redesign #9.) |

### 2.3 Functional design (`functional_design.md`) claims vs. reality

- "Memory Query API: Frontend can query memory for stats, run semantic searches, or build context packs" — **no UI exists** for any of this. The Story Bible tab does not even have a text filter.
- "Context pack" visibility — retrieval happens server-side; the writer never sees *what the AI knew* when it wrote. Directly feeds the black-box distrust pattern documented in the research (§4 of research report).
- The FDD's own state model (Generated → PendingApproval → UserEdited → Approved) is real in data, but the UI communicates state almost exclusively via button enable/disable rather than visible status.

---

## 3. Heuristic Audit (per screen)

Heuristics referenced: Nielsen's 10 usability heuristics (N1 visibility of system status, N2 match between system and real world, N3 user control & freedom, N4 consistency & standards, N5 error prevention, N6 recognition over recall, N7 flexibility & efficiency, N8 aesthetic & minimalist design, N9 help users recognize/recover from errors, N10 help & documentation).

### 3.1 Login / Register

- **H-1 (N4, N9 — trust):** "Forgot your password?" link and GitHub/Google OAuth buttons render with no backend behind them. Decorative dead ends on the front door. *(Severity: low in a single-user app; corrosive to trust in a product.)* Resolution per user decision #18: remove auth entirely in favor of a local profile.

### 3.2 Dashboard

- **H-2 (N1):** Project cards show title/description/genres/date but zero progress signal (no word count, no draft status, no "last worked on X"). The sidebar "Project" stats block only appears *after* you open a project (portal from ProjectDetail).
- **H-3 (N4):** Sidebar identity shows hardcoded "User / Writer" regardless of account.
- **H-4 (N5):** Delete uses `window.confirm` — inconsistent with the app's own dialog components, and the 15-day recovery promise lives only inside that native popup.

### 3.3 Project Detail shell (`ProjectDetail.tsx`)

- **H-5 (N1, performance):** The entire project document is re-fetched every 3 seconds forever (`setInterval(fetchProject, 3000)`), regardless of whether anything is running. On the real project this made the renderer freeze repeatedly during the audit (screenshot capture timed out several times). Polling also silently rewrites state under the user.
- **H-6 (N6):** Five tabs (Project Info / Overview / Story Bible / Chapter Outline / Story) fragment one creative artifact across silos. To act on editorial feedback about a chapter, the writer must remember bible facts from one tab, outline promises from another, and the prose from a third. Recognition-over-recall is violated at the information-architecture level.
- **H-7 (N2):** Tab and label vocabulary is developer-shaped: "Overview" actually means "Concept"; "Story" contains drafts; "Project Info" is a read-only dump of the creation form (PRD said all of it should be editable — it is not).

### 3.4 Overview tab (concept)

- **H-8 (N8, N3 — critical):** All historical concepts render stacked on one page (7 on the audited project; ~15,000px tall), *each* with its own live "Approve & Proceed" and "Request Rewrite" buttons. Seven competing primary CTAs for the same decision, most of them acting on stale artifacts. Version history is being simulated by page length.
- **H-9 (N1):** Generation shows a full-screen `fixed inset-0` blocking overlay with a timer. The writer cannot read their notes, other drafts, or the bible while the AI works — the opposite of a cowriter. (User decision #10: background generation is worth the scope.)
- **H-10 (N1, N4):** The pitch flow opens a modal; if the browser refreshes mid-flow, pitches and the jazz transcript are gone (component state only), though the backend persists the transcript. Recovery requires regenerating at real dollar cost.
- **H-11 (N2):** Empty state advertises the *old* data model ("Story Arc (3-Act Structure)" with four act cards) — teaching the writer a structure the backend no longer produces.
- **H-12 (N3):** "Request Rewrite" sends empty feedback (`requestConceptRewrite(..., '', token)`) — the writer cannot say *what* to change. The one interaction where the writer could steer is a blind button.

### 3.5 Story Bible tab

- **H-13 (N2 — critical):** Items render as raw JSON blobs with escape sequences in textareas: `{"rule": "The AI is never a character... — ...", "source": "Story Concept"}`. Writers are asked to hand-edit serialized dicts.
- **H-14 (N6, N7):** 182 items, flat list, no grouping by type/entity/chapter, no search, no filter, no sort. The FDD's semantic memory metadata (type/importance/chapter) exists in the backend and is unused here.
- **H-15 (N5):** "Save Story Bible" writes the entire array back at once; a stray keystroke in blob #57 is silently canon. No per-item history, no provenance link to the passage that generated the fact.
- **H-16 (trust, research §4):** Canon updates on approval are silent and wholesale. The research identifies silent canon mutation as a top distrust trigger (Sudowrite's bible invents details writers absorb unknowingly). User decision #11: replace with auto-memory + review queue + ask-the-canon.

### 3.6 Chapter Outline tab

- **H-17 (N1):** Outline "Editorial Feedback" includes the evaluator's own confusion, shown verbatim to the writer: *"The submitted passage is a chapter outline, not narrative prose — no actual sentences of fiction exist to evaluate."* The pipeline graded an outline against a prose rubric and the UI surfaced the category error as if it were craft feedback.
- **H-18 (N3):** Outline approval is one-way; no unapprove, no way to see what bible updates approval will cause before committing (they're extracted and appended silently).
- **H-19 (N7):** One-at-a-time dropdown navigation with no overview of the chapter sequence — no board/list where a novelist would reorder or see gaps. (Matters less for short-form; matters a lot for the novel mode.)

### 3.7 Story / Chapter Writing tab

- **H-20 (N3 — critical):** The manuscript is read-only. The "Edit" button has no onClick handler. The only writable prose surface in the whole app is the empty-state textarea before any chapter exists. For a product whose target user "knows craft and wants the tool out of the way," there is nowhere to write.
- **H-21 (N4, N9):** "Export" button — also no handler. Two of the four buttons on the primary content card do nothing.
- **H-22 (N2):** Draft-vs-chapter conflation: 4 regenerations of one short story are stored and labeled "Chapter 1–4"; the dropdown says "Chapter 4" while the content's own first line reads "# Chapter 1: The Gradient". Positional numbering masquerades as structure. Markdown headers render unprocessed (`#` visible).
- **H-23 (N6, N8):** Editorial feedback: 26 strengths + 18 issues in a flat `<details>` dump, ordered by dimension rather than severity, every issue labeled MINOR, none anchored to the text they quote. Craft-level annotations ("'Something moved behind her eyes' approaches cliché") sit unlinked from the sentence they critique, thousands of pixels away. The research is unambiguous that the editorial-letter + anchored-margin-comment container is what this audience trusts (research §3, §5).
- **H-24 (N3):** Per-issue action is impossible — the only lever is whole-chapter "Rewrite," which is disabled until editor feedback exists (the dependency is communicated only via a tooltip). All-or-nothing rewriting is precisely the "walls of regenerated prose" anti-pattern the research flags; it also destroys the writer's own line edits (user-written vs AI-written text is not distinguished anywhere).
- **H-25 (N5):** Co-writing submit hardcodes `chapter_number: 1` (`ChapterTab.tsx`), so a second user-written chapter would collide with the first. Symptom of co-writing being bolted on rather than first-class.
- **H-26 (N1):** "Diff" generates *files on the server's disk* and reports their paths in a toast ("Diff files created: C:\\...\\prev.txt and ..."). A developer affordance leaked into a writer's UI.

### 3.8 Calibration page

- **H-27 (positive finding):** The Rules/Examples manager is the best-organized screen in the app — dimensioned rules with point values, enable toggles, examples with scores. But it is completely disconnected from the writing flow: nothing in a review links back to the rule that produced a deduction, and nothing here shows which rules actually fired recently. (User decision #12 makes this linkage a core trust feature.)

### 3.9 Cross-cutting

- **H-28 (N1):** `ContextUsage` is captured in state and deliberately ignored (`const [, setContextUsage] = useState(...)`); `TokenUsageBar`/`ProjectStatusCard` were built for it and never mounted. Cost/context is invisible despite real per-click dollar costs. (User decision #17: surface it, and make it the substrate of a value/cost eval loop.)
- **H-29 (N9):** Error handling is a single dismissible red banner at page top with raw `error.message` (often a stringified HTTP error). No retry affordances, no distinction between "provider timed out, your money was not spent" and "generation failed halfway."
- **H-30 (N7):** No keyboard affordances anywhere in the writing surfaces; everything is button-click driven.

---

## 4. Where "Coach / Editor / Cowriter" Breaks Down

**The coach appears only as a corpse.** Jazz dialogue — the one place the writer could watch two crafted personas reason about *their* story — runs to completion server-side, then renders (if you don't refresh) as a collapsed transcript of a finished conversation. The writer was never invited. This is a wizard wearing a coach's jacket: input form → hidden deliberation → output artifact. User decision #8 (interactive jazz) is the direct fix.

**The editor writes brilliant letters and slides them under the door, shredded.** The critique content is genuinely strong — evidence-quoted, fix-proposing, rubric-anchored (see the "single-POV likeability debt" issue on the audited concept: quotes the exact goal line, names the risk, proposes two concrete character beats as fixes). But it arrives as an unranked wall, unanchored to the manuscript, with no way to accept, reject, or interrogate a single point, and no visible connection to the calibration rules that generated the scores. Everything the research says earns trust — anchoring, prioritization, per-item control, "what would move this up" — is missing at the presentation layer while already existing in the data layer.

**The cowriter never yields the keyboard.** "Co-writing mode" is a textarea that disappears once content exists. After that, the human is a reviewer of AI output, not a writer: read-only prose, whole-document regeneration, single undo, no marking of what the AI wrote vs. what the human wrote. The user's #1 decision (writer holds the pen; AI critiques and expands on explicit request; AI text always identifiable) inverts this correctly.

**The black-box moments, enumerated:** what context the AI retrieved before writing (invisible); why a score is a 7 (rubric exists, link doesn't); what the bible learned from an approval (silent append); what a Rewrite will preserve or destroy (unknowable); what a generation costs (hidden); why the app is frozen for 90 seconds (timer with no stages).

---

## 5. Prioritized Findings

P0 = blocks the product thesis; P1 = major trust/usability damage; P2 = polish/consistency.

| # | Priority | Finding | Why this priority |
|---|---|---|---|
| 1 | **P0** | No writable manuscript; dead Edit/Export buttons (H-20, H-21) | The target user's core loop (write → get critique) is impossible. Every other fix is moot without a real editor surface. |
| 2 | **P0** | Feedback unanchored, unranked, un-actionable per-item (H-23, H-24) | The product's best asset (critique quality) is unusable at exactly the moment of trust formation. Research: anchored, per-item, rejectable suggestions are *the* trusted idiom. |
| 3 | **P0** | Draft/chapter conflation; no version history (H-8, H-22) | Data model lies to the writer about their own work; approval CTAs on stale artifacts risk wrong-artifact actions. |
| 4 | **P0** | Silent canon mutation; unusable bible UI (H-13–H-16) | Continuity errors are the user's stated top complaint about AI writing; the memory system meant to fix them is opaque and hand-hostile. |
| 5 | **P1** | Blocking generation + ephemeral jazz (H-9, H-10, jazz §4) | Turns collaboration into a slot machine pull. Background jobs + persistent/interactive jazz are the user's chosen fixes (#8, #10). |
| 6 | **P1** | 3-second full-document polling (H-5) | Real jank now; becomes untenable with background jobs. Replace with job-status polling/SSE scoped to running work. |
| 7 | **P1** | Provenance absent: score→rule, fact→source, AI-text→origin (H-27, H-28, user #7/#12) | Core trust feature per user decision; the data (calibration rules, sources on bible items) already exists. |
| 8 | **P1** | Frontend renders abolished data model (H-11, §2.2) | Actively re-teaches the writer a structure the pipeline no longer uses; misrepresents jazz output. |
| 9 | **P1** | Rewrite with empty feedback; no steering anywhere (H-12, pitch flow) | The writer's intent has no channel into the system between "form fields" and "approve/reject." |
| 10 | **P1** | Wrong-rubric evaluation surfaced verbatim (H-17) | Cheap to fix (route outline reviews to outline rubric); expensive to trust-repair every time a writer sees it. |
| 11 | **P2** | Cost/context invisible (H-28) | User wants it as an eval/value substrate, not just a display. |
| 12 | **P2** | Auth theater: dead OAuth, forgot-password (H-1); replace with local profile (user #18) | Friction with no function in a single-user app. |
| 13 | **P2** | Dashboard progress-blindness, hardcoded identity (H-2, H-3) | Matters more as project count grows. |
| 14 | **P2** | `window.confirm` deletes, raw error toasts, server-path toasts (H-4, H-26, H-29) | Consistency and error-recovery polish. |
| 15 | **P2** | Co-writing `chapter_number: 1` collision (H-25) | Latent data bug; moot if redesign replaces the flow, must-fix if not. |

---

## 6. Out-of-Scope Suggestions (noted, not designed here)

Per the phase constraints these are recorded as suggestions, not built into the redesign docs/prototype:

- **Self-improvement loop** (user #17): app researches newly available models (e.g., via OpenRouter), benchmarks them against calibration examples, and proposes provider/model changes on a value/cost basis. Depends on the cost/eval logging designed in the FDD; the loop itself is a future phase.
- **Provider architecture revisit** (user #17 question): current backend shells out to the Claude Code CLI as a subprocess (per 2026-03-20 migration). Recommendation and tradeoffs are addressed in `docs/fdd.md` §Provider, since it materially affects streaming/interactive-jazz feasibility.
- **Trace reviewer integration**: the standalone trace tool (port 8877) overlaps with the provenance features; consider folding it into the app's admin surface eventually.
