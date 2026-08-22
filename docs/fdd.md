# Blue Pencil 2.0 — Functional Design Document

**Date:** 2026-07-03
**Status:** Redesign proposal; input to a future implementation phase.
**Prototype:** `prototype/` (fresh build, mocked data — see the archived project history (private-repo only) for how it maps to phases)

Conventions used below: every screen section ends with **States** (empty / loading / error) because the current app's biggest polish gaps are exactly there. "AI text" means text whose provenance is `ai_draft` or `ai_edit` (see §3).

---

## 1. Information Architecture

```
Library (project list)
└── Project Workspace  ← single working surface, no tab silos
    ├── Manuscript (center, always visible, always editable)
    ├── Rail (right, one panel at a time):
    │   ├── Review     (editorial letter + comment list)
    │   ├── Story      (concept + outline/beats)
    │   ├── Canon      (bible: browse, review queue, ask)
    │   ├── Jazz       (live writers' room + past transcripts)
    │   ├── History    (versions, diffs, restore)
    │   └── Voice      (anchors, drift flags)
    ├── Job tray (bottom-right, persistent): running/finished AI jobs + cost
    └── Project footer: word count, form (short story/novel), session cost
Studio (global, replaces Calibration page): rules, examples, cost ledger, model settings
```

Navigation notes:

- **No login.** App boots to Library under a local profile (`~/.ghostwriter/profile.json` or equivalent). Existing JWT/auth stack is removed from the UX; the API keeps a single implicit local user.
- **Novel projects** add a left **chapter list** (reorderable, with status dots: empty / drafted / reviewed / done). Short stories have no chapter scaffolding — one manuscript with revision passes (this kills the "4 drafts stored as Chapters 1–4" pathology at the data-model level).
- Rail panels deep-link (e.g. clicking a margin comment opens Review; clicking a canon citation opens Canon at that fact).

## 2. Screens & Interactions

### 2.1 Library

Grid of project cards: title, form badge (Short story / Novel), word count, last-worked timestamp, a one-line "where you left off" (last event: "Editorial letter ready", "3 canon items awaiting review"), and session-to-date cost. Actions: open, rename, duplicate, delete (soft, 15-day recovery — in-app dialog, not `window.confirm`), New Project.

**New Project** is deliberately small: title, form (short story / novel), optional genre(s), optional target length, optional seed text ("paste anything — a logline, a fragment, nothing"). No audience dropdowns, no chapter-count math — those move to project settings for novels and are AI-suggested defaults. From here the writer lands directly in the Workspace with the manuscript focused.

**States.** Empty: single centered "Start a project" card with a secondary "or open the Jazz room to find an idea" (creates a scratch project). Loading: skeleton cards. Error: inline retry card, message in plain words, never a raw HTTP string.

### 2.2 Workspace — Manuscript

A real prose editor (serif, comfortable measure, typewriter-quiet chrome):

- Full editing always — including during AI jobs. **No blocking overlays anywhere in the redesign.**
- Markdown-lite: headings render, `#` never shows raw.
- **Attribution rendering:** AI-origin text is tinted (subtle background wash + a gutter tick, colorblind-safe; a legend in the footer). Writer edits inside an AI block progressively claim it (§3). A footer toggle "show attribution" turns tinting on/off; export always offers "flatten attribution."
- **Selection toolbar** (appears on select): Ask editor (targeted review of the selection) · Expand (outline beat → prose, J3) · Continuity check · Ask canon (prefilled with selection) · Add to canon (proposes a fact into the review queue).
- Comment anchors show as underlines with gutter dots colored by severity; clicking opens the comment card in the Review rail scrolled into position (and vice versa).
- Autosave with visible status ("Saved · v12 draft"); explicit **Snapshot** button to name a version.

**States.** Empty: placeholder line "Write, paste, or press ⌘J for the jazz room." Loading (project open): document skeleton. Error (save failure): sticky banner with retry + local-draft guarantee ("your text is kept locally until saved").

### 2.3 Review rail (J1)

Two stacked layers:

**Editorial letter** (top, collapsible): written in the persona's voice, structured as (1) overall read + what's working, (2) rubric scorecard — each dimension shows score, the anchor sentence for that band, and *"to move this from 6→7: …"*, (3) prioritized plan as **Must / Should / Could** groups linking to their comments. A "why these scores?" affordance opens the rules that fired (Studio deep-link). Letters are persisted per reviewed version.

**Comment list**: every issue/strength as a card — severity chip (Must/Should/Could or Strength), dimension, one-line summary, the **quoted evidence** (click = scroll manuscript to span), proposed fix. Card actions:

- **Apply fix** → AI produces a *surgical diff* limited to the anchored span (± a sentence of context). Diff renders inline in the manuscript (old/new). Accept applies it (attribution: `ai_edit` until claimed); reject discards. For AI-drafted spans the writer may enable "auto-apply fixes to AI text" per review; writer-authored text is always diff-gated (user decision #7).
- **Dismiss** (optionally "with reason" — logged to the ledger as negative signal; repeated dismissals of a rule surface in Studio as "this rule annoys you — retire it?").
- **Discuss** → threaded reply on the card; the model answers grounded in the rubric/rule and the manuscript; the thread persists.

Bulk affordances: filter by severity/dimension/state (open/applied/dismissed); "next open comment" keyboard flow (J/K).

Requesting a review: **Request review** button (scope: whole draft / selection / since-last-review), depth (Letter only / Letter + line comments), persona visible with its rubric. Runs as a background job.

**Anchoring rule:** every issue must carry a verbatim quote of the text it critiques; the backend validates the quote exists in the reviewed version (fuzzy match tolerance for whitespace); non-matching issues render un-anchored in a "general notes" bucket rather than silently dropped — the failure is visible, per the bad-evidence-is-worse-than-none finding.

**States.** Empty (never reviewed): a quiet card explaining what a review produces + the Request button — no fake placeholder scores. Loading: the job tray shows progress ("Editor reading… · pass 2/3 · $0.41 so far"); rail shows letter skeleton only after content starts streaming. Error: the failed job stays in the tray with the provider error translated ("The editor timed out; nothing was charged for the failed pass. Retry?") and a retry that reuses the same inputs.

### 2.4 Story rail (concept & outline)

- **Concept** is a document, not a form: freeform sections (premise, characters, arc, world rules, stakes — whatever jazz produced or the writer wrote). Editable like the manuscript, reviewable like the manuscript (same letter/comments machinery at concept scope). No 4-act boxes, no enum stakes — the UI finally matches the loosened backend model.
- **Outline / beats**: a list of beats (short story) or per-chapter beat lists (novel). Each beat: title + summary + status (idea/drafted/done, advisory only). Beat actions: Expand (J3), reorder (drag), "ask editor about this beat."
- Cross-links: characters mentioned in the concept link to their canon entries.

**States.** Empty: two buttons — "Write it yourself" (opens blank concept doc) and "Develop it in the jazz room." Loading/error: same job-tray pattern as reviews.

### 2.5 Jazz room (J2)

A full-height panel (or focused view) showing the writers'-room conversation:

- **Live stream:** writer-persona and editor-persona turns render as they generate (token streaming). A subtle "round 2 of ≤5" indicator; the editor's exit signal renders as a natural closing note, never a raw `[JAZZ_COMPLETE]` sentinel.
- **Interjection:** an input box is always present. Between turns it injects immediately ("Note from the author: …" enters the dialogue); mid-turn it queues and the UI says so. This is the core "coach" interaction (user decision #8c).
- **Pitches:** when pitches emerge they render as cards in the stream. Actions per card: *Develop this* · *Steer* (free-text: "like this but darker" → new pitch round) · plus *None of these — new directions* and *I'll write my own* (drops to blank concept). (User decision #9.)
- **Crystallize:** after development rounds, "Crystallize into concept" produces the concept document in the Story rail, marked AI-origin, with a link back to the transcript that produced it.
- **Transcripts persist** as project artifacts, listed in the panel ("Session · Mar 31 · 4 rounds · $0.62"), reopenable read-only.

**States.** Empty: "Bring a seed or come empty-handed" + start button showing estimated cost range. Loading: the stream itself is the loading state; a heartbeat shimmer on the active speaker. Error: the room posts a system line ("The editor lost the thread (provider timeout). Resume from round 2?") — resume reuses persisted transcript as context, per the existing session-fallback design.

### 2.6 Canon rail (J4)

Three sub-views:

- **Browse:** facts grouped by entity/type (Characters, World rules, Timeline, Objects, Style guardrails), searchable. Each fact: clean text (never raw JSON), source chip ("Draft v7 ¶14" — click to open the passage), status (approved / proposed / retired), edit + retire actions. Editing an approved fact creates a new version of the fact (audit trail).
- **Review queue:** AI-proposed facts after approvals/continuity runs. Card: proposed text, source quote, dedupe hint ("similar to existing: El's eyes — grey"). Approve / edit-then-approve / reject. Badge count on the rail icon. **Nothing enters canon except through this queue** (user decision #11).
- **Ask the canon:** chat-style query box ("what does Mina know about the photograph?") → answer composed *only* from approved facts, each sentence cited with fact chips; "I don't have that in canon" is a valid answer and offers "search drafts instead."

**Continuity check** (from selection toolbar or review depth option): flags render as margin comments of type Continuity with both sides shown ("Draft says the window is 12 hours; canon says 72 — canon source: v5 ¶3"). Actions: fix draft (diff) / update canon (queues a change) / dismiss.

**Continuity gate (decided 2026-07-03 — automatic for AI generations).** Continuity errors are empirically asymmetric: AI-generated text causes them, writer text doesn't, and risk grows with story length and generation length. Therefore:

- Every AI generation job that produces **scene prose against approved canon** (Expand, apply-fix beyond trivial spans) runs a built-in verify-and-repair pipeline **before delivery**: (1) the context pack is built deterministically — entity-link the beat/selection, pull *all* approved canon facts for those entities plus rolling recent-scene summaries and a timeline-state snapshot, injected as a hard-constraint block; the generation's structured output includes a fact-compliance self-audit. (2) A cheap verifier pass (Sonnet/Haiku-class) cross-checks the draft against scoped canon. (3) Clear violations go to a *surgical repair* pass — bounded edit, never a rewrite. (4) The draft arrives with a **continuity report**: facts checked, auto-repairs applied (each a visible, revertible diff citing its canon source), and any ambiguous flags left for the writer (a contradiction that might be intentional development is flagged, never silently "fixed").
- **Exempt: jazz crystallization** (decided 2026-07-05, §7 item 5). Crystallize produces a *concept document*, not scene prose, and runs during idea/develop when canon is typically empty. A concept is the *source* of future canon, not something that can contradict it, so gating it against scene-level facts is a category error (and the gate's own skip-2 — no entity-linked approved facts — would no-op it anyway). Crystallize is therefore **not** gated and attaches no continuity report; it stays fully attributed (`origin=ai_draft`, `job_id`) as an AI-origin document.
- Generation stays beat/scene-sized, never chapter-at-once — shorter generations drift less.
- For writer-authored text the check remains on-demand only (selection toolbar, or bundled into a requested review). No always-on watcher for the person who doesn't make the errors.
- Auto-repair rate per model is logged to the ledger and feeds the model-routing table (§5).
- **Cost profile:** the gate is scoped to the generated chunk + entity-linked canon + rolling summaries — its input (~3–5k tokens) is roughly constant regardless of manuscript length. Verifier ≈ $0.006 (Haiku) / ~$0.02 (Sonnet); repair fires only on violations (~$0.02). Against an ~$0.09 Opus expansion that is a 10–20% add-on, versus ~$0.09+ plus writer time for each manual point-it-out-and-regenerate cycle it replaces. Skip conditions: expansion < ~100 words, or entity-linking finds zero relevant canon facts. Verifier runs Haiku-first with escalate-on-flag; gate cost and catch rate are ledger-tracked so the policy is tunable with evidence. (Full-manuscript continuity sweeps scale with length — that is why they remain writer-triggered.)

**States.** Empty: "Canon builds itself as you approve drafts — nothing to review yet." Loading: per-query spinner inline in Ask. Error: inline retry per sub-view.

### 2.7 History rail (J5)

- Timeline of versions: named snapshots + auto-snapshots (before each applied fix batch, each expansion, each restore). Entry shows: name, timestamp, word count delta, badges for attached artifacts (letter, continuity report).
- **Diff view:** side-by-side or inline, any two versions; attribution colors preserved in the diff so the writer can see *whose* words changed.
- **Restore** creates a new version from the old one (never rewrites history).

**States.** Empty: "v1 will appear when you first save." Error: diff-failure falls back to plain both-versions view.

### 2.8 Voice rail (J6)

- **Anchors:** ordered list of prose samples (writer-pasted or "proposed from your recent drafts" — proposals need approval, same queue philosophy). Each anchor shows a one-line style digest the model derived ("long periodic sentences; concrete tech nouns; dry understatement").
- **Usage:** reviews and expansions declare which anchors they used (part of the context-pack disclosure).
- **Drift flags:** a review dimension; drift comments quote the offending span and the nearest anchor for contrast.

**States.** Empty: "Add 1–3 passages that sound like you — or let the app propose some after ~2,000 words."

### 2.9 Job tray & cost (cross-cutting)

- Bottom-right tray lists jobs: type, status (queued/streaming/done/failed), live cost accumulation, cancel button. Done jobs deep-link to their artifact (letter, expansion diff, pitches). Persisted server-side: a refresh or crash reconstructs the tray (no lost generations — audit H-10 fix).
- **Cost chips** appear wherever an action will spend money: buttons show estimates ("Request review · ~$0.40–0.80"), artifacts show actuals.
- **Ledger** (Studio): every AI call logged with timestamp, project, action type, model, prompts + outputs (full text), token counts, dollars, latency, and **outcome** (accepted / partially applied / dismissed / regenerated) — the value/cost eval substrate (user decision #17). Filterable, exportable (jsonl). Trace-reviewer functionality folds in here eventually (suggestion, not scope).

### 2.10 Studio (global)

- **Rules & Examples:** the existing calibration manager, visually integrated, plus two new columns per rule: "fired N times / dismissed M times (last 30 days)" — closing the loop from reviews.
- **Ledger:** §2.9.
- **Models:** per-action model assignment (defaults: drafting/letter = Opus-class; line comments/continuity extraction = Sonnet-class; canon Q&A embedding/lookup = cheapest) with observed cost/quality stats per assignment pulled from the ledger. This is the manual precursor to the future self-improvement loop (out of scope, noted in PRD).

### 2.11 Export

Per project: Markdown (always) and DOCX (manuscript with clean typography; optional appendices: editorial letters, canon). "Flatten attribution" default-on for export. epub listed as future.

---

## 3. Provenance & Attribution Model

The load-bearing trust feature (user decisions #7, #12).

- Text is stored as blocks; each block carries `origin: writer | ai_draft | ai_edit` plus `job_id` (which AI call produced it) for AI origins.
- **Claiming:** when the writer edits inside an AI block, the edited sentence(s) flip to `writer` (sentence-granularity claiming; the block splits as needed). A "claim all" action exists per block and per document. This is deliberately coarse — perfect character-level lineage is not attempted (PRD risk log).
- **Rendering:** AI spans tinted; tooltip shows origin + job link ("Drafted by editor-suggested fix · Mar 31 · view job").
- **Rules:** AI may directly modify `ai_draft`/`ai_edit` blocks when the writer enabled auto-apply for that review; any change to `writer` blocks must go through an accept/reject diff. Enforced server-side, not just in UI.
- **Critique provenance:** every issue carries `rule_ids` / rubric dimension refs; UI renders "because: [rule chip]". Every canon fact carries `source: {version_id, quote}`.
- **Context disclosure:** every job stores its context pack (facts retrieved, anchors used, transcript referenced); the artifact's "what the AI knew" affordance renders it. Kills the black-box retrieval problem (audit §4).

## 4. Background Jobs & Realtime

- All AI work runs through a **job service**: `POST /jobs` (type + params) → persisted job row → worker executes → events streamed.
- Transport: **SSE** per project (`GET /projects/{id}/events`) carrying job status, token streams (jazz turns, letter text), and artifact-ready notices. Frontend keeps one EventSource per open project; **the 3-second full-project poll is removed** (audit #6).
- Jobs are resumable/reconstructable: on reconnect the client fetches job state + persisted partials, then re-subscribes.
- Cancellation: writer-initiated cancel marks the job canceled and stops billing at the last completed provider call.

## 5. Provider Architecture (answers redesign-questions #17)

**Current state:** the backend shells out to the **Claude Code CLI** as a subprocess (`--session-id`/`--resume` for continuity) — the 2026-03-20 migration. That was pragmatic, but it blocks the redesign's core interactions: no token streaming (jazz can't render live), coarse timeout/error semantics (the known intermittent `concept.final_revision` failures), a session store outside the app, no native token/cost accounting, and JSON-by-convention rather than schema-enforced output.

**Recommendation: migrate the provider layer to the official Anthropic Python SDK (`anthropic`), keeping the same provider interface so orchestration code is minimally disturbed.** What each pain point maps to:

| Need | SDK mechanism |
|---|---|
| Live jazz / streaming letters | `client.messages.stream(...)` → relay deltas over SSE |
| Session continuity (today: `--resume`) | App-owned `messages[]` history + **prompt caching** (`cache_control`) — cached prefix reads at ~10% input price, replicating the CLI session economy while keeping transcripts in our DB (already the durable source of truth per the jazz spec) |
| Structured concepts/reviews without repair loops | Structured outputs (`client.messages.parse()` / `output_config.format` with JSON schema) — replaces most of `concept_validator`'s repair machinery |
| Cost ledger | `response.usage` (incl. cache read/write tokens) + `count_tokens` for pre-estimates; exact per-call accounting |
| Per-action model choice (Studio §2.10) | Model per request: Opus-class for drafting/letters, Sonnet-class for line passes, Haiku-class for cheap classification/extraction |
| Reliability | SDK retries/timeouts, typed errors → honest tray messages ("nothing was charged") |

**Model routing (decided 2026-07-03).** The app determines which model to use via a per-action routing table, not hardcoded strings:

1. **Defaults per job type:** drafting / editorial letters / jazz → Opus-class (`claude-opus-4-8`); line-comment passes / continuity verification / canon extraction → Sonnet-class; classification and canon-Q&A retrieval → Haiku-class. Every job looks up its model at dispatch.
2. **Studio Models panel** exposes the table as editable dropdowns (no redeploy); options are populated live from the Models API (`client.models.list()`), so new models appear automatically.
3. **Ledger feedback:** per-action, per-model acceptance-rate and cost curves come from ledger outcomes; routing changes are evidence-based, and this is the substrate the future self-improvement loop would automate. Early dynamic rule: if a cheap-model pass fails validation (e.g., unanchorable evidence quotes), auto-retry once on the tier above and log the escalation.

**Multi-model flexibility:** the user's future self-improvement loop contemplates OpenRouter benchmarking. Keep the provider interface abstract (it already is) so an OpenRouter-backed implementation can be added for benchmark runs; the primary runtime path is the Anthropic SDK. *Uncertainty flagged:* whether cross-vendor models ever become a runtime path (vs. benchmark-only) is not settled by steps 1–3; the ledger will provide the evidence either way.

## 6. Data Model (delta sketch)

- `projects`: drop chapter-count/length form fields into `settings`; add `form: short_story | novel`.
- `documents` (new): manuscript / concept / outline docs; blocks with provenance (§3).
- `versions` (new): snapshots per document; `artifacts` (letters, continuity reports, pitch sets, transcripts) reference `version_id`.
- `reviews` (new): letter + issues[]; each issue: severity, dimension, quote + anchor, fix, state (open/applied/dismissed/discussing), rule_ids.
- `canon_facts` (new, replaces embedded `story_bible` array): text, entity, type, status, source, history[]. **Retrieval (decided 2026-07-04):** no external service — the whole approved canon renders into a byte-stable, prompt-cached block (short-form corpora are ~6k tokens); an embedded-Chroma adapter is deferred until a project's canon outgrows the budget. Hindsight is not used by canon and is removed entirely in Phase 6 (it was observed down during Phase-0 verification, silently emptying context packs, and its reflect calls bill outside the ledger). Full rationale: `docs/plans/2026-07-04-canon-system.md` §2.
- `jobs` + `ledger_entries` (new): §2.9/§4.
- Migration: one-time script maps existing bible items (parsing the JSON blobs) into `canon_facts` as `approved`, existing chapters of short-story projects into versions of one manuscript document.

## 7. Unsettled Decisions (flagged, with tradeoffs)

1. **Editor tech for the manuscript — DECIDED (2026-07-03): TipTap (ProseMirror). Spike PASSED (2026-07-04):** `frontend/src/workspace/__tests__/anchorSpike.test.ts` proves on a 500-word doc that anchors survive insertions/deletions before them, are unmoved by edits after them, hold through 25 scattered edits, and that a deletion swallowing an anchor is *detectable* (`mapResult.deleted`) so the comment can rebind to "general notes" rather than mis-anchor. Headings render as nodes (no raw `#`).
2. **Sentence-level vs block-level claiming** (§3): sentence-level chosen for the spec, but if implementation proves fiddly, block-level with a "claim" button is an acceptable fallback — flag at Phase 2.
3. **Letter persona voice — DECIDED (2026-07-03):** one consistent house-editor voice with genre-aware rubrics. Genre personas dropped from scope entirely (no Studio toggle).
4. **Continuity checking cadence — DECIDED (2026-07-03):** asymmetric. Automatic verify-and-repair gate on every AI generation (see §2.6 Continuity gate); on-demand only for writer-authored text. Corresponding check added to roadmap Phase 3/4 done-criteria.
5. **Jazz crystallization is exempt from the continuity gate — DECIDED (2026-07-05):** this refines item 4. The §2.6 gate targets AI-generated **scene prose** that could contradict **approved canon**; crystallize produces a *concept document*, not scene prose, and runs during idea/develop when canon is typically empty. Rationale: (a) a concept is the *source* of future canon, not something that can contradict it; (b) `run_gate`'s skip-2 (no entity-linked approved facts) would no-op it at concept time anyway; (c) gating a book-jacket-style summary against scene-level facts is a category error. Crystallize therefore attaches no continuity report but stays fully attributed (`origin=ai_draft`, `job_id`) as an AI-origin document. Expand-a-beat (scene prose into the manuscript) remains gated — it is the first production caller of the gate. §2.6's job enumeration was amended to drop "jazz crystallization" accordingly (Phase 4, task J4).
