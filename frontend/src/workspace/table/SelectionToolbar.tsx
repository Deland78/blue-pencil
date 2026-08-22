/**
 * SelectionToolbar (GW3 Phase 1, "The Desk", Task 6).
 *
 * A floating "red-pencil" popover that appears above the writer's selection,
 * porting the prototype's `.seltool`. This phase ships exactly ONE verb —
 * "Bring to the table" — but the verbs are supplied by an extensible registry
 * (`verbsFor(doc, phase)`) so later phases add doc- and phase-specific verbs
 * (Tighten, Push back, Check canon, …) without touching this component. If the
 * registry yields no verbs, the toolbar does not render — no dead controls.
 */
import { useLayoutEffect, useRef, useState } from 'react';

import type { TextSelection } from './useTextSelection';
import { CURRENT_PHASE, verbsFor, CONTINUE_HERE, type Verb, type VerbContext } from './verbs';
import { MAX_QUOTES, type Quote } from './quotes';
import './selection.css';

// The verb registry lives in `./verbs` so later phases extend it without
// touching this component (and so the toolbar's `.tsx` only exports a
// component). Re-export the types callers of the toolbar need.
export type { Verb, VerbContext, VerbRule } from './verbs';

/** The reason shown on the disabled primary verb when the tray is full. */
const TRAY_FULL_REASON = 'Tray is full — remove a chip';

export interface SelectionToolbarProps {
  /** The active selection, or null to hide. */
  selection: TextSelection | null;
  /** Current app phase; drives the verb registry. Defaults to CURRENT_PHASE. */
  phase?: number;
  /**
   * The chips already on the table. Drives the "tray full" disabled state on the
   * primary verb (and is available for later dup-aware affordances).
   */
  quotes?: Quote[];
  /** Called (as the "Bring to the table" verb's action) with the selection. */
  onBringToTable: (selection: TextSelection) => void;
  /**
   * Pre-fill the composer with a quoted question (the Phase-2 ask-the-room
   * verbs). Optional — a bare toolbar (tests) omits it, and those verbs then
   * no-op rather than throw. Threaded into the verb context.
   */
  onPrefillComposer?: VerbContext['prefillComposer'];
  /**
   * POST a structured draft request to the Writer (the Phase-3 verbs). Optional —
   * a bare toolbar (tests) omits it, and those verbs then no-op rather than throw.
   * Threaded into the verb context.
   */
  onPostStructured?: VerbContext['postStructured'];
  /**
   * Queue a canon-extraction job over the selection (the Phase-6 "Pull facts"
   * verb). Optional — a bare toolbar (tests) omits it, and the verb then no-ops
   * rather than throw. Threaded into the verb context.
   */
  onPullFacts?: VerbContext['pullFacts'];
  /**
   * Commit a whole concept section to canon (the GW3.3 §5.6 "Commit section to
   * canon" verb). Optional — a bare toolbar (tests) omits it, and the verb then
   * no-ops rather than throw. Threaded into the verb context.
   */
  onCommitSection?: VerbContext['commitSection'];
  /**
   * Read the manuscript's LAST block id. "Continue from here" appends at the very
   * end, so it is offered ONLY when the selection sits in this final block — a
   * mid-document selection would misplace the writer's intent (J). A GETTER (not a
   * value) so the owner never reads its editor ref during render; omitted, or
   * returning null (editor not ready), leaves the verb ungated.
   */
  getLastBlockId?: () => string | null;
  /** Optional override for non-primary verbs (later phases); defaults to `verb.run`. */
  onRunVerb?: (verb: Verb, selection: TextSelection) => void;
}

const MARGIN = 10; // viewport clamp inset (px), matching the prototype
const GAP = 8; // gap above the selection rect (px)

export function SelectionToolbar({
  selection,
  phase = CURRENT_PHASE,
  quotes = [],
  onBringToTable,
  onPrefillComposer,
  onPostStructured,
  onPullFacts,
  onCommitSection,
  getLastBlockId,
  onRunVerb,
}: SelectionToolbarProps): React.ReactElement | null {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);

  // "Continue from here" appends at the end of the draft, so gate it to a
  // selection in the FINAL manuscript block — a mid-document selection would
  // misplace the intent (J). Ungated when the last block id is unknown.
  const lastBlock = getLastBlockId?.() ?? null;
  const continueMisplaced = (v: Verb): boolean =>
    v.id === CONTINUE_HERE.id &&
    lastBlock != null &&
    !!selection &&
    (selection.doc !== 'manuscript' || selection.blockId !== lastBlock);
  const verbs = (selection ? verbsFor(selection.doc, phase) : []).filter(
    (v) => !continueMisplaced(v),
  );
  const atCap = quotes.length >= MAX_QUOTES;
  // Re-measure whenever the selection or the verb set changes. Keyed by a
  // stable string so identical rects don't thrash placement.
  const rectKey = selection
    ? `${selection.rect.top}:${selection.rect.left}:${selection.rect.width}`
    : '';

  useLayoutEffect(() => {
    if (!selection || verbs.length === 0 || !ref.current) {
      setPos(null);
      return;
    }
    const el = ref.current;
    const { top, left, width } = selection.rect;
    const w = el.offsetWidth;
    const h = el.offsetHeight;
    let nextLeft = left + width / 2 - w / 2;
    nextLeft = Math.max(MARGIN, Math.min(nextLeft, window.innerWidth - w - MARGIN));
    const nextTop = Math.max(GAP, top - h - GAP);
    setPos({ top: nextTop, left: nextLeft });
    // rectKey covers selection geometry; verbs.length covers the verb set.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rectKey, verbs.length]);

  if (!selection || verbs.length === 0) return null;

  const activeSelection = selection;
  const ctx: VerbContext = {
    bringToTable: onBringToTable,
    // Phase-2 ask-the-room verbs pre-fill the composer; a toolbar without the
    // wiring (tests) gets a no-op rather than a thrown "not a function".
    prefillComposer: onPrefillComposer ?? (() => {}),
    // Phase-3 structured verbs post a draft request; same no-op-when-unwired rule.
    postStructured: onPostStructured ?? (() => {}),
    // Phase-6 "Pull facts" queues a canon extraction; same no-op-when-unwired rule.
    pullFacts: onPullFacts ?? (() => {}),
    // GW3.3 "Commit section to canon" queues a whole-block extraction; same rule.
    commitSection: onCommitSection ?? (() => {}),
  };
  // ONE interception path for EVERY verb (primary included) so later phases add
  // verbs without special-casing the first one: a caller-supplied `onRunVerb`
  // sees them all; otherwise each verb's own `run` fires against the toolbar ctx.
  const runVerb = (verb: Verb): void => {
    if (onRunVerb) onRunVerb(verb, activeSelection);
    else verb.run(activeSelection, ctx);
  };

  const primary = verbs.filter((v) => v.primary);
  const secondary = verbs.filter((v) => !v.primary);

  return (
    <div
      ref={ref}
      className="bp-seltool"
      role="toolbar"
      aria-label="Selection actions"
      style={{
        position: 'fixed',
        top: pos ? pos.top : selection.rect.top,
        left: pos ? pos.left : selection.rect.left,
        // Hidden until measured so it never flashes at the wrong spot.
        visibility: pos ? 'visible' : 'hidden',
      }}
      // Keep the underlying text selection alive while the writer clicks a verb.
      onMouseDown={(e) => e.preventDefault()}
    >
      {primary.map((verb) => (
        <button
          key={verb.id}
          type="button"
          className={`bp-seltool-btn primary${atCap ? ' bp-disabled' : ''}`}
          // At the cap the primary verb is a real disabled control WITH a reason,
          // never a dead button that silently no-ops.
          disabled={atCap}
          title={atCap ? TRAY_FULL_REASON : undefined}
          aria-label={atCap ? TRAY_FULL_REASON : undefined}
          onClick={() => runVerb(verb)}
        >
          <span className="bp-seltool-mark" aria-hidden="true">
            ✎
          </span>
          {verb.label}
        </button>
      ))}
      {primary.length > 0 && secondary.length > 0 && (
        <div className="bp-seltool-sep" aria-hidden="true" />
      )}
      {secondary.map((verb) => (
        <button
          key={verb.id}
          type="button"
          className="bp-seltool-btn"
          onClick={() => runVerb(verb)}
        >
          {verb.label}
        </button>
      ))}
    </div>
  );
}
