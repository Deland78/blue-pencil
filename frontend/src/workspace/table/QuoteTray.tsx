/**
 * QuoteTray (GW3 Phase 1, "The Desk", Task 6).
 *
 * The stack of quote chips sitting above the composer — the fragments the writer
 * has brought to the table. Presentational and controlled: the parent owns the
 * `quotes` array (deduped/capped via `addQuote` in `quotes.ts`) and handles
 * removal. Chips stack from any source (a manuscript chip and a letter chip
 * coexist); each shows its source label + a truncated snippet and an × to
 * remove it. The tray renders nothing when empty (its empty state is absence).
 *
 * Colour: editor-authored sources (the letter, continuity report) get the
 * vermillion red-pencil edge; every other source gets the blue-pencil edge.
 * The source LABEL carries the meaning, so the colour is reinforcement, never
 * the sole signal — safe for colour-blind readers, and no green / dark red.
 */
import type { Quote } from './quotes';
import { docLabel, snippet } from './quotes';
import './selection.css';

/** Docs written in the editor's red pencil (vs. the writer/AI blue pencil). */
const EDITOR_SOURCES: ReadonlySet<string> = new Set(['letter', 'continuity']);

export interface QuoteTrayProps {
  quotes: Quote[];
  /** Remove the chip at `index` from the table. */
  onRemove: (index: number) => void;
  /**
   * The chip index to flash when the writer re-brings a fragment already on the
   * table — paired with `flashSignal` so re-flashing the SAME index retriggers.
   */
  flashIndex?: number | null;
  /** Bumped by the parent to fire a flash (even for an unchanged flashIndex). */
  flashSignal?: number;
}

export function QuoteTray({
  quotes,
  onRemove,
  flashIndex = null,
  flashSignal = 0,
}: QuoteTrayProps): React.ReactElement | null {
  if (quotes.length === 0) return null;

  return (
    <div className="bp-quote-tray" role="list" aria-label="Quotes on the table">
      {quotes.map((quote, index) => {
        const label = docLabel(quote.doc);
        const editorSrc = EDITOR_SOURCES.has(quote.doc);
        const isFlashing = flashIndex === index;
        // Composite key: source identity + index keeps stacked duplicates-by-
        // position stable even before dedup (dedup lives in addQuote). The
        // flashing chip folds `flashSignal` into its key so a repeat bring of the
        // SAME chip remounts it and the CSS pulse replays — no JS timer/state.
        const key = `${quote.doc}:${quote.blockId ?? quote.pid ?? ''}:${index}${
          isFlashing ? `:flash${flashSignal}` : ''
        }`;
        return (
          <div
            key={key}
            role="listitem"
            className={`bp-qchip${editorSrc ? ' editor-src' : ''}${
              isFlashing ? ' bp-qchip-flash' : ''
            }`}
          >
            <div className="bp-qchip-body">
              <div className="bp-qsrc">{label}</div>
              <div className="bp-qtext" title={quote.text}>
                {`“${snippet(quote.text)}”`}
              </div>
            </div>
            <button
              type="button"
              className="bp-qx"
              aria-label={`Remove quote from ${label}`}
              onClick={() => onRemove(index)}
            >
              {'✕'}
            </button>
          </div>
        );
      })}
    </div>
  );
}
