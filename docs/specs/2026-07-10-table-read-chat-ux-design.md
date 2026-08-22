# The Table Read — chat-first UX prototype (design brief)

**Date:** 2026-07-10 · **Status:** approved direction (user selected all recommended options)
**Deliverable:** standalone clickable prototype in `prototype-chat/` — no build step, no backend, all AI scripted. Completely separate from `frontend/` and from the existing `prototype/` (which stays untouched).

## What the user asked for

> "Much more flexibility in interacting with the Editor, Writer or both. I want to be able to select any text from manuscript, concept, editor's letter or other feedback and ask questions in a chat format. This is a significant shift to make this a more unstructured UX."

Clarified decisions:
1. **Form:** standalone mock prototype (like `prototype/`, scripted AI).
2. **Relationship:** chat becomes the **primary spine** — a reimagined workspace, not an overlay. Structured artifacts (editorial letter, diffs, canon facts, riffs) become **cards inside the conversation**.
3. **Personas:** Editor + Writer addressable **in one thread** — a three-way writers'-room feel.
4. **Powers:** discussion + **proposed edits as diff cards** you accept/reject. Writer still holds the pen.

## The concept — "The Table Read"

Publishing's own ritual: the work is read at a table, with your editor and your writing partner sitting across from you. The Blue Pencil world survives — the manuscript is still a paper galley on an ink-dark desk — but the rails are gone. In their place: **one continuous conversation at the table**.

**The keystone:** the existing provenance language *is* the cast list.
- **Black ink** — you. Your messages, your prose.
- **Blue pencil** — the Writer. Drafts, proposals, continuations. Accepted proposals enter the manuscript as blue-pencil text until you claim them (edit → they turn black).
- **Red pencil** — the Editor. Critique, scores, "why" answers, canon challenges.

The chat thread literally renders each participant in their ink. Provenance and interlocutor become the same visual system. Nothing in the app needs a legend twice.

## Layout (desktop-first)

Two panes, one desk:

- **Left (~58%) — The Galley.** The document under discussion, with a switcher: **Manuscript · Concept · Editor's Letter · Continuity · Canon Book**. Every document is selectable text. The letter/continuity/canon views are readable documents now, not rails — the letter reads like a letter.
- **Right (~42%) — The Table.** One scrolling conversation: you, the Editor, the Writer. Composer pinned at the bottom.
- Top bar: project title, word count, session cost meter (the ledger heartbeat survives), link back to library concept (can be a non-functional affordance in the demo, or a simple library screen).

## Core interaction: select → quote → ask

1. Select any text in **any** left-pane document → a floating action appears: **“Bring to the table”** plus contextual quick verbs.
2. The selection lands in the composer as a **quote chip** (shows source doc + snippet). Chips stack — you can quote the manuscript *and* a line of the editor's letter in one question.
3. Address your question: persona toggle in the composer — **Editor / Writer / Both** (also honors typing `@editor` / `@writer`). Default: Editor for critique-shaped sources (letter, continuity), Writer for manuscript prose, Both available always.
4. Send → the reply **streams** in. Replies cite sources with **citation chips**; clicking any chip in thread history scrolls the left pane to the exact span (switching documents if needed) and flash-highlights it.

Contextual quick verbs by source:
- Manuscript selection: *Why flagged? · Tighten · Continue from here · Check canon · Kick it around*
- Editor's letter / margin note selection: *Why? · Push back · Show me the fix*
- Concept selection: *Does the draft deliver this? · Riff on this*
- Canon fact selection: *Where is this used? · Challenge this*

## Message & card types in the thread

1. **Plain messages** — streaming text in each persona's voice/ink. The Editor is precise, warm-but-exacting; the Writer is generative, options-forward.
2. **User messages with quote chips** — the quoted span rendered as an attached chip.
3. **Diff proposal card** (Writer, blue) — label, before/after with word-level diff highlighting, **Accept / Revise… / Decline**. Accept applies to the manuscript live (paragraph turns blue-pencil, chip appears); the card collapses to a receipt line ("Applied to ¶11"). Revise… produces an alternative take.
4. **Editorial letter card** (Editor, red) — the letter arrives *in the thread* as an expandable card: opening paragraph + 5 dimension scores + Must/Should/Could plan. Also readable as a full document in the left pane. Selecting any sentence of it quotes it back to the table.
5. **Canon cards** — answers to canon questions cite fact chips; mid-conversation the system may surface a **proposed fact card** (e.g. Mina's photograph) with **Approve / Reject** inline. The Canon Book document updates on approve.
6. **Riff card** ("kick it around" — the Jazz room absorbed into the table) — Editor and Writer talk *to each other* in a visually nested exchange, streaming in live. Pitches surface as mini-cards with **Take** (becomes a diff proposal) and **Steer…** (you interject; the riff responds).
7. **Dividers** — quiet session markers ("This morning · Draft v4", "After the letter").

## Composer

- Multi-line input, Enter to send, Shift+Enter newline.
- Quote-chip tray above the input (chips removable).
- Persona segmented control: **✎ Editor · ✍ Writer · Both** with each option in its ink.
- Suggestion chips when idle (self-guiding demo): e.g. *"Why only a 7 on character agency?" · "Kick around Mina's reversal" · "How long does the collapse take?"*
- When "Both" is addressed, both respond in sequence — and they should **disagree productively at least once** in scripted content (the demo's money moment).

## Scripted demo (the 5-minute tour — must all work)

Seeded thread on load (feels lived-in): a divider, the editorial letter card (delivered), one short already-resolved exchange.

1. **Select in manuscript** — the "reorganizing behind her eyes" phrase (comment c2) → *Why flagged?* → Editor explains (voice-anchor reasoning from seed data) → offers to have the Writer take a pass → **diff card** (c2's before/after) → **Accept** → ¶11 updates as blue-pencil in the galley.
2. **Select in the editor's letter** — the "Character agency: 7" score line → ask *why?* → Editor elaborates using the score's anchor/up text.
3. **Ask Both** — quote the kill-switch paragraph, ask "is this working?" → Editor and Writer answer in turn with genuinely different takes (Editor: craft restraint praise; Writer: offers to push the bathos further — you can decline).
4. **Canon question** — "How long does the collapse take?" → answer with fact chip **f2** → clicking the chip opens Canon Book at that fact.
5. **Riff** — *Kick around Mina's reversal* → nested Editor↔Writer exchange streams in → a pitch card → **Take** → diff proposal → decline it (to show decline flow).
6. **Proposed canon fact** — after any manuscript question touching Mina, the photograph fact (q2) surfaces as a proposal card → **Approve** → appears in Canon Book.
7. **Free typing** — anything unscripted gets a plausible generic response from the addressed persona that references the quote text if present (fallback templates; never dead air).
8. **Continue from here** — cursor/selection at manuscript end → Writer streams two continuation paragraphs as a diff-style proposal → Accept → blue-pencil paragraphs appended.

## Standing rules (from CLAUDE.md — apply to the prototype too)

- **No dead controls**: every rendered button acts or isn't rendered.
- **Empty/loading/error states**: streaming states everywhere AI "thinks"; an empty-table state (fresh project, e.g. via a second project entry) with an inviting first-run prompt ("Select anything and bring it to the table"); a scripted one-off failure state is a nice-to-have (e.g. one action shows a retry affordance) but not required.

## Materials & constraints

- Seed content: **copy and adapt `prototype/data.js`** (Sample Story manuscript, letter, comments c1–c5/s1–s2, canon facts/queue/ask). Reuse its before/after fixes as diff-card content. Don't import from `frontend/` or link to `prototype/` files — copy what's needed.
- Aesthetic: night-desk world of the Blue Pencil prototype is the starting point, but this is a **new room** — evolve it. Invoke the `frontend-design` skill and push craft: the three-ink system, paper galley vs. table contrast, streaming that feels like handwriting arriving. Avoid generic chat-app look (no bubbles-with-avatars SaaS default); this should feel like *publishing*, not Slack.
- Tech: vanilla HTML/CSS/JS, `index.html` opens by double-click, fonts from Google Fonts only, everything else local. Keep files: `index.html`, `styles.css`, `app.js`, `data.js`, `README.md` (with a "what to try" tour like the old prototype's).
- Selection handling must work across all left-pane documents (use `window.getSelection()`, resolve to doc/paragraph ids).
- Accepted diffs must actually mutate the in-memory manuscript and re-render (provenance flips to blue-pencil); claiming (click into blue paragraph and type → turns black) should carry over from the old prototype if cheap, else a "claim" affordance on the paragraph flag.

## Out of scope

- Any backend, persistence, or real AI calls.
- Mobile layout (don't break below ~1100px, but don't design for it).
- History/versions, Studio, job tray — the demo is about the table.
- Migrating the real app (that's a later phase decision after the demo lands).
