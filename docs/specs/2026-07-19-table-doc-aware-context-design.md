# GW 3.x — Table Doc-Aware Persona Context — Design Spec

**Date:** 2026-07-19
**Status:** APPROVED-WITH-AMENDMENTS (Fable spec-review 2026-07-19). Amendments folded in below; execution plan the archived project history (private-repo only).

**Amendments applied (Fable spec-review):**
1. §7/§2 — the empty-manuscript concept-read offer **already shipped GW3.2** (`TablePane.askForRead`, `routers/table.py` 409 guard, "Concept read" label). Item C is redefined as **doc-aware basis on the Concept tab** (D6, in scope): on the Concept tab, "Ask for a read" fires `basis="concept"`.
2. D2 — **union** preamble semantics: the concept-framing preamble fires when `context_doc == "concept"` **OR** `_concept_mode(quotes)` (preserves today's quote-trigger exactly, adds the tab trigger). Riff keeps its own quote-trigger; delegated legs inherit the mode via the once-resolved `persona_ctx`.
3. §4.1 — `_load_concept` best-effort (exception → `""`, `get_concept` `None` → `""`); concept-mode empty renders "(no concept written yet)". Excerpt renders deterministically: concept block texts joined with blank lines → first `CONCEPT_LIGHT_WORD_BUDGET` words → "…" only when truncated.
4. §4.1 — in `run_table_turn`, read the author turn + extract `context_doc` **before** `load_persona_context`.
5. §4.3 — `TablePane` gets the active doc via a click-time getter from `WorkspacePage` (the `getManuscriptEmpty` pattern); shared with the C fold-in.
6. D4 — **four** substrate variants (editor×2, writer-family×2); one-time cache invalidation on deploy; the excerpt is head-stable (concept tail edits don't invalidate manuscript-mode caches).
7. Cosmetic — prompts file is `backend/app/prompts/table_prompts.py`.
**Target release:** GW 3.x table papercut (own slice; branch e.g. `gw3.5/table-doc-context`)
**Origin:** GW 3.1 UAT + live repro 2026-07-19 (screenshot): a writer on the **Concept** tab with a saved, populated concept asked the Editor "provide feedback and suggestions on the concept" and got *"there's no concept in front of me… the manuscript slot is empty."*

## 1. Overview

The Table Read **chat** personas (Editor / Writer conversational replies) never receive the **concept** document. Their only ambient context is **canon**; the concept and manuscript reach them only as **quotes the writer brings to the table**. So asking the Editor about "the concept" without first selecting and bringing it yields a persona that literally has no concept in front of it — even though it is saved and on screen.

Fix: make the persona context **doc-aware** — driven by which galley doc the writer is working in when they send a message. Working in the concept → the personas read the concept; drafting the manuscript → they keep a light premise-sized concept plus canon and the passages brought. The manuscript body stays quote-driven either way (it can be novel-sized — never ambient).

| Mode (active galley doc at send-time) | Persona ambient context | Manuscript |
|---|---|---|
| **Concept** | **full concept** + canon | not injected (as today) |
| **Manuscript** (default) | **light concept excerpt** + canon | quote-driven (as today) |

Standing GW3 rules apply: no dead controls; colorblind-safe (n/a here); every AI call ledgered (this changes prompt *content*, adds no new calls or workflow ids).

## 2. Current state (verified 2026-07-19)

- **Ambient persona context is canon-only.** `load_persona_context(project)` (`table_prompts.py:176-191`) returns `{rules, examples, anchors, canon}` — no concept, no manuscript. The Editor/Writer substrates (`_editor_substrate`, `_writer_substrate`) render rules + calibration + canon (+ anchors/constraints for the writer); split into a **cacheable prefix + persona tail** (provider-hardening, GW 3.2).
- **The chat turn** (`run_table_turn`, `table_pipeline.py:169`) loads `persona_ctx` once (`:182`); each leg's `user_prompt = quote_block(quotes_brought) + thread_context(history)` (`:247-248`). Document text reaches the model ONLY via brought quotes or the conversation.
- **A concept-mode seam already exists** but is **quote-triggered**: `_concept_mode(quotes)` / `concept_mode_preamble()` / `concept_preamble_for(quotes)` (`:144-166`) prepend a concept-framing preamble to the persona **tail** when *every* quote is from the concept doc. It carries framing, not the concept's content, and never fires on a no-quote turn (the repro).
- **The letter is different code and already concept-capable:** `run_table_letter(..., basis="manuscript" | "concept")` (`:344-354`) reads the full concept when `basis="concept"`. (Chat has no equivalent.)
- **The concept doc** is `concept_service.get_concept(project_id)["blocks"]` (each block `.text`); reused already by `_crosscheck_basis`. The project also has a creation-time `description` field (a short premise) — see D3 alternative.

## 3. Design decisions

**D1 — The table turn carries a `context_doc` signal from the frontend.** The composer stamps each author message with the active galley doc at send-time (`"manuscript" | "concept"`), stored on the **author turn payload**. `run_table_turn` reads it to choose the persona-context mode. Absent/unknown → **`manuscript`** (back-compat for old clients + the primary writing surface). The signal is per-message, so switching tabs mid-conversation changes the next turn's mode — which matches the writer's mental model ("discuss what I'm looking at").

**D2 — Concept mode (`context_doc == "concept"`): inject the FULL concept + canon; no manuscript.** The concept content joins the **cacheable substrate** (so it caches like canon); the existing concept-mode preamble/framing stays on the persona tail. The active-tab trigger **supersedes** the quote-based `_concept_mode` for choosing the mode; the quote-based path remains a fallback when `context_doc` is absent (so today's behavior is unchanged for old clients that happen to quote the concept).

**D3 — Manuscript mode (default): canon + a LIGHT concept excerpt + quote-driven manuscript.** "Light" = a **bounded excerpt** of the concept prose — the first `CONCEPT_LIGHT_WORD_BUDGET` (~100) words, capped with an ellipsis, under a "Story concept" label. Rationale: the premise is orienting context the personas should always have while drafting, but the *full* concept would spend the draft turn's budget and compete with canon (the authority for facts). The manuscript body is **never** made ambient (novel-sized) — passages are brought as quotes, as today.
  - *Alternative considered:* use the project `description` field as the light form (authored concise). Rejected as the default because it is set at creation and can go stale; a capped excerpt of the live concept doc always reflects the current premise. (Easy to switch if the user prefers.)

**D4 — Caching stays healthy: two stable substrate variants per project.** The substrate now varies by mode (manuscript-substrate with the light concept; concept-substrate with the full concept), each **byte-identical across its own turns** → each caches. A concept **edit** invalidates the concept-substrate (and the light excerpt) exactly as a canon edit invalidates canon today — correct, the material changed.

**D5 — Scope: the chat personas, with the shared substrate flowing through.** `load_persona_context` is shared by editor / writer / proposal / append / riff. All read the same `context_doc`, so a proposal fired from the concept tab is concept-mode and one from the manuscript tab is manuscript-mode — which is the honest behavior (a proposal writes manuscript prose, so it will normally be manuscript-mode). No per-persona special-casing.

## 4. Component specs

### 4.1 Backend
- `load_persona_context(project, context_doc: str = "manuscript") -> dict` — gains the mode param; adds a `"concept"` key rendered **full** (concept mode) or **light** (manuscript mode). New renderer `_concept_section(concept_text: str, *, full: bool) -> str` + `_load_concept(project)`; a `CONCEPT_LIGHT_WORD_BUDGET` config constant (~100). `_editor_substrate` / `_writer_substrate` include the concept section (in the cacheable prefix).
- `run_table_turn` reads `context_doc` off the author turn payload (default `"manuscript"`), passes it to `load_persona_context`, and uses it to select the concept-mode preamble (replacing / augmenting the quote-only `_concept_mode` trigger per D2). `table_riff` / `table_proposals` receive `persona_ctx` as today (already mode-resolved).

### 4.2 API
- The author-turn create (table send) accepts optional `context_doc: "manuscript" | "concept"`, validated + stored on the turn payload. Absent → treated as `"manuscript"`.

### 4.3 Frontend
- The composer (WorkspacePage / TablePane send path) includes the current `activeDoc` (`"concept"` when the Concept galley tab is active, else `"manuscript"`) on each table message. No new UI — it reads the already-known active tab.

## 5. Testing & gates (TDD)

- **Backend:** concept mode → `load_persona_context(..., "concept")` includes the FULL concept, excludes the manuscript; manuscript mode → includes a concept excerpt **capped at the word budget** (a long concept is truncated with "…"), plus canon; absent/unknown `context_doc` → manuscript default. The concept-substrate is byte-stable across two turns with an unchanged concept (cache), and changes when the concept is edited. `run_table_turn` routes the author-turn `context_doc` into the persona context (a concept-tab turn with no quotes now has the concept in the Editor's system prompt — the repro, fixed).
- **Frontend:** the composer sends `context_doc` matching the active galley tab; switching tabs changes the value sent on the next message.
- Backend `pytest tests/unit/ -q` (2-known-failures contract); frontend lint/tsc/test/build green.

## 6. Risks

- **Stale concept vs. canon** in manuscript mode: the light excerpt could describe something canon has since overridden. Mitigated by framing — canon is labeled the authoritative facts, the concept the premise; the persona prompt already privileges canon.
- **Cache variants:** two substrate prefixes per project instead of one (mild); concept edits invalidate the concept-substrate (correct, not a regression).
- **Signal absent** (old client / a non-galley send): defaults to manuscript mode with the light concept — safe, strictly better than today (today the concept never appears).

## 7. Out of scope

- **The letter's basis default** — "Ask for a read" reading an empty manuscript when only the concept has content (the other half of the UAT note). A sensible fix is to default/offer `basis="concept"` when the manuscript is empty; its own small follow-up, not this slice.
- **Full manuscript as ambient context** (budget — stays quote-driven).
- **A UI control to force a mode** (the active tab is the signal; no dead control added).
