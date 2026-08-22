/**
 * Selection verb registry (GW3 Phase 1, "The Desk", Task 6).
 *
 * The set of actions the SelectionToolbar offers on a selection lives here, not
 * in the component, so later phases add doc- and phase-specific verbs (Tighten,
 * Push back, Check canon, …) by pushing onto `VERB_RULES` — the toolbar never
 * changes. This phase ships exactly one verb, "Bring to the table".
 *
 * Kept in a plain `.ts` module (no component) so the toolbar's `.tsx` only
 * exports its component (react-refresh) and the registry stays independently
 * importable and testable.
 */
import type { TableAddressed, TableTurnRequest } from '../api';
import type { TextSelection } from './useTextSelection';

/**
 * The app's current GW3 phase. The one source of truth for "which verbs are
 * live" — call sites (WorkspacePage, SelectionToolbar's default) read this
 * instead of a bare literal, so bumping the phase to add verbs is a one-line
 * change here. Phase 2 lights the ask-the-room verbs (Why flagged? / Tighten /
 * Why?) that pre-fill the composer with a quoted question. Phase 3 ("The Slips")
 * lights the STRUCTURED verbs (Show me the fix / Continue from here / Check
 * canon) that post a typed draft request straight to the Writer, and upgrades
 * Tighten from a prose prefill to a proposal request. Phase 4 ("The Riff")
 * lights "Kick it around" — a structured `{mode:"riff"}` post that kicks off the
 * nested Editor↔Writer exchange (manuscript + concept spans). Phase 6 lights
 * "Pull facts" on manuscript + concept spans — a canon-extraction job over the
 * selected passage — and (GW3.3) "Commit section to canon" on concept spans, a
 * whole-block extraction. Both are minPhase 6.
 */
export const CURRENT_PHASE = 6;

/** A callable action offered on a selection. */
export interface Verb {
  id: string;
  label: string;
  /** Primary verbs are styled as the lead action (blue pencil). */
  primary?: boolean;
  /**
   * Who a composer-prefilling verb addresses (editor/writer/both). Advisory
   * metadata for the verb's `run`; the ask-the-room verbs carry it, BRING does not.
   */
  addressed?: TableAddressed;
  /**
   * The SHORT question the verb prefills into the composer (e.g. "Why is this
   * flagged?"). The selected passage rides separately as a quote chip, never
   * inlined here. Advisory metadata; the ask-verbs' `run` is derived from it.
   */
  template?: string;
  /** Run the verb against the current selection, given the toolbar's callbacks. */
  run: (selection: TextSelection, ctx: VerbContext) => void;
}

/** Callbacks the toolbar hands a verb when it runs. Grows as phases add verbs. */
export interface VerbContext {
  bringToTable: (selection: TextSelection) => void;
  /**
   * Pre-fill the composer with a SHORT question addressed to a persona (the
   * Phase-2 ask-the-room verbs). `template` is the final text — a bare question
   * like "Why is this flagged?"; the selected passage rides separately as a
   * quote chip (via `bringToTable`), NOT inlined here. The writer can edit it
   * before sending. A no-op if the composer isn't wired (e.g. a bare-toolbar test).
   */
  prefillComposer: (
    selection: TextSelection,
    opts: { addressed: TableAddressed; template: string },
  ) => void;
  /**
   * POST a STRUCTURED draft request straight to the Writer (Phase 3). Unlike
   * `prefillComposer` (which seeds an editable message the writer sends), this
   * fires immediately: the selection rides as the manuscript quote chip on the
   * turn, `mode` names the draft leg (a span `proposal` or a continue-from-here
   * `append`), and `text` is the short instruction. Wired in TablePane (its
   * doSend → postTableTurn chain, now carrying `request`). A no-op when unwired.
   */
  postStructured: (
    selection: TextSelection,
    opts: { mode: TableTurnRequest['mode']; text: string },
  ) => void;
  /**
   * Pull canon facts from the selected passage (Phase 6 #1). Fires the A4
   * extraction job for the selection; the proposed facts arrive at the desk as
   * fact slips. Required (like prefillComposer/postStructured) — the toolbar
   * supplies a no-op fallback when the owner hasn't wired it (a bare-toolbar test).
   */
  pullFacts: (selection: TextSelection) => void;
  /**
   * Commit a whole concept SECTION to canon (GW3.3 §5.6). Unlike pullFacts
   * (which extracts from the selected span verbatim), the owner reads the entire
   * anchor block's text via the concept editor handle's `getBlockText(pid)` and
   * queues the A4 extraction over the WHOLE section — the selection only names
   * WHICH section. Concept-scoped (only the concept editor exposes getBlockText
   * over quotable blocks). Required — the toolbar supplies a no-op fallback when
   * the owner hasn't wired it (a bare-toolbar test).
   */
  commitSection: (selection: TextSelection) => void;
}

/** A registry entry: which verb, from which phase, for which docs. */
export interface VerbRule {
  /** Verb is available from this phase onward. */
  minPhase: number;
  /** '*' = every doc, or an explicit list of doc keys. */
  docs: '*' | readonly string[];
  verb: Verb;
}

/** The one Phase-1 verb: pull the selection onto the table. */
export const BRING_TO_TABLE: Verb = {
  id: 'bring-to-table',
  label: 'Bring to the table',
  primary: true,
  run: (selection, ctx) => ctx.bringToTable(selection),
};

/**
 * Phase-2 ask-the-room verbs. Each pulls the selection onto the table as a
 * normal QUOTE CHIP (the capped bringToTable path, so its `block_id` reaches the
 * backend prompt — real grounding) AND pre-fills the composer with a SHORT,
 * editable question addressed to a persona. The verb NEVER inlines the selected
 * prose into the message: the quote flows through the quotes pipeline instead,
 * so a long passage can't blow up the composer text and grounding rides on the
 * chip. The writer reads the question, tweaks it, and sends when ready (the verb
 * never posts).
 *
 * ONE factory derives every ask-verb from its `{ addressed, question }` so the
 * question string lives in exactly one place (no template-vs-run drift): the
 * `template` metadata IS the prefilled text.
 */
function askVerb(config: {
  id: string;
  label: string;
  addressed: TableAddressed;
  question: string;
}): Verb {
  const { id, label, addressed, question } = config;
  return {
    id,
    label,
    addressed,
    template: question,
    run: (selection, ctx) => {
      // Grounding rides on the quote chip (block_id → backend prompt), not on
      // inlined prose. Bring first, then seed the short question.
      ctx.bringToTable(selection);
      ctx.prefillComposer(selection, { addressed, template: question });
    },
  };
}

export const WHY_FLAGGED: Verb = askVerb({
  id: 'why-flagged',
  label: 'Why flagged?',
  addressed: 'editor',
  question: 'Why is this flagged?',
});

export const WHY_NOTE: Verb = askVerb({
  id: 'why-note',
  label: 'Why?',
  addressed: 'editor',
  question: 'Why this note?',
});

/**
 * Check canon (Phase 3) — an ask-the-Editor question about whether the selected
 * span holds up against approved canon. Pure prose ask (the existing factory),
 * addressed to the Editor; no new plumbing. The Editor answers strictly from the
 * Canon Book (its reply may propose a fact slip if it spots something missing).
 */
export const CHECK_CANON: Verb = askVerb({
  id: 'check-canon',
  label: 'Check canon',
  addressed: 'editor',
  question: 'Is this consistent with canon?',
});

/**
 * Tighten (Phase 3). Posts a structured `proposal` request: the Writer drafts a
 * span-diff slip directly, no composer round-trip. (Its earlier phase-2 prose
 * prefill is retired now that CURRENT_PHASE is 3 — that branch was unreachable.)
 */
export const TIGHTEN: Verb = {
  id: 'tighten',
  label: 'Tighten',
  addressed: 'writer',
  template: 'Tighten this.',
  run: (selection, ctx) =>
    ctx.postStructured(selection, { mode: 'proposal', text: 'Tighten this.' }),
};

/**
 * Show me the fix (Phase 3) — post a span `proposal` request to the Writer for
 * the selected manuscript span; the reply is a diff slip (Accept / Revise… /
 * Decline). Manuscript-scoped: the span the fix rewrites IS the selection, so a
 * letter-note selection (which carries no manuscript anchor on the selection
 * itself) is out of scope here — a reader jumps from a letter note to its span
 * first, then asks for the fix there.
 */
export const SHOW_FIX: Verb = {
  id: 'show-fix',
  label: 'Show me the fix',
  // NOT primary: only the tray-backed "Bring to the table" is the primary verb
  // (its at-cap disabling keys on the tray). A structured verb posts directly —
  // it never touches the tray, so it must not inherit the at-cap disabled state.
  addressed: 'writer',
  run: (selection, ctx) =>
    ctx.postStructured(selection, { mode: 'proposal', text: 'Show me the fix.' }),
};

/**
 * Continue from here (Phase 3) — post an `append` request to the Writer: draft
 * continue-from-here blocks after the selection. The selection rides as the
 * quote so the Writer knows WHERE "here" is; the instruction defaults to a plain
 * "Continue from here."
 */
export const CONTINUE_HERE: Verb = {
  id: 'continue-here',
  label: 'Continue from here',
  addressed: 'writer',
  run: (selection, ctx) =>
    ctx.postStructured(selection, { mode: 'append', text: 'Continue from here.' }),
};

/**
 * Kick it around (Phase 4) — post a structured `{mode:"riff"}` request: the
 * Editor and Writer kick the selected span around in a nested exchange, then
 * hand up pitch slips (Take / Steer… / Decline). The selection rides as the
 * quote so both personas know what they're riffing on. Manuscript + concept
 * scoped (a span you can pull a proposal from). The spec's "Riff on this" is
 * this same verb — one entry, no synonym duplication (dead-control hygiene).
 */
export const KICK_IT_AROUND: Verb = {
  id: 'kick-it-around',
  label: 'Kick it around',
  addressed: 'both',
  run: (selection, ctx) =>
    ctx.postStructured(selection, { mode: 'riff', text: 'Kick this around.' }),
};

/**
 * Pull facts (GW3 P6 #1) — extract canon facts from the selected passage. Fires
 * a background extraction job; the proposed facts arrive at the desk as fact
 * slips (Approve/Reject). Offered on manuscript + concept spans (a source you can
 * pull durable facts from), NOT the read-only docs. Non-primary (it never touches
 * the quote tray, so it must not inherit the at-cap disabled state).
 */
export const PULL_FACTS: Verb = {
  id: 'pull-facts',
  label: 'Pull facts',
  run: (selection, ctx) => ctx.pullFacts(selection),
};

/**
 * Commit section to canon (GW3.3 §5.6) — the concept-only successor to the
 * retired ConceptGalleyDoc per-block "Commit section to canon" button. A
 * selection anywhere inside a concept block queues a canon extraction over that
 * block's WHOLE text (the owner reads it via the concept editor's
 * `getBlockText(pid)`), so the writer never has to select the exact section
 * boundaries. Direct-action (no composer round-trip) and non-primary (it never
 * touches the quote tray, so it must not inherit the at-cap disabled state).
 * Concept-scoped: only the concept editor exposes whole-block text over the
 * quotable `data-pid` hosts (the read-only docs are prose; the manuscript pulls
 * facts from the span, not "commits a section").
 */
export const COMMIT_SECTION: Verb = {
  id: 'commit-section',
  label: 'Commit section to canon',
  run: (selection, ctx) => ctx.commitSection(selection),
};

/**
 * The verb registry. Extensible by construction: later phases push rules with a
 * higher `minPhase` and/or a specific `docs` list. Order here is render order.
 */
export const VERB_RULES: VerbRule[] = [
  { minPhase: 1, docs: '*', verb: BRING_TO_TABLE },
  // Phase-2 ask-the-room verbs, doc-scoped: manuscript spans ask the Editor why
  // they're flagged / the Writer to tighten; a letter note asks the Editor why.
  { minPhase: 2, docs: ['manuscript'], verb: WHY_FLAGGED },
  { minPhase: 2, docs: ['manuscript'], verb: TIGHTEN },
  { minPhase: 2, docs: ['letter'], verb: WHY_NOTE },
  // Phase-3 structured verbs — all manuscript-scoped (they post a draft request
  // against a manuscript span): the Writer drafts the fix / continues the scene,
  // or the Editor checks the span against canon.
  { minPhase: 3, docs: ['manuscript'], verb: SHOW_FIX },
  { minPhase: 3, docs: ['manuscript'], verb: CONTINUE_HERE },
  { minPhase: 3, docs: ['manuscript'], verb: CHECK_CANON },
  // Phase-4 riff verb — manuscript + concept spans kick off a nested exchange.
  { minPhase: 4, docs: ['manuscript', 'concept'], verb: KICK_IT_AROUND },
  // Phase-6 pull-facts verb — manuscript + concept spans queue a canon extraction.
  { minPhase: 6, docs: ['manuscript', 'concept'], verb: PULL_FACTS },
  // GW3.3 commit-section verb — concept-only; queues a whole-block extraction
  // (the successor to the retired ConceptGalleyDoc per-block button).
  { minPhase: 6, docs: ['concept'], verb: COMMIT_SECTION },
];

/**
 * Verbs offered for a doc at a given phase. Empty when nothing applies (e.g. a
 * phase below every verb's `minPhase`) — the toolbar then refuses to render.
 */
export function verbsFor(doc: string, phase: number): Verb[] {
  return VERB_RULES.filter(
    (rule) => phase >= rule.minPhase && (rule.docs === '*' || rule.docs.includes(doc)),
  ).map((rule) => rule.verb);
}
