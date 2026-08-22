/**
 * The Table's quote model (GW3 Phase 1, "The Desk", Task 6).
 *
 * A `Quote` is a fragment the writer has pulled onto the table from a galley
 * doc or from the manuscript, to hand to the chat as context. The shape mirrors
 * the backend quote `{ doc, block_id, text }`; Task 7 maps `blockId -> block_id`
 * at the API boundary. Galley docs identify their fragment with a `pid`
 * (paragraph id) and carry no block id, so `blockId` is null and `pid` holds the
 * id; the manuscript identifies its fragment with the stamped `blockId` and has
 * no `pid`. Keeping both fields lets one tray stack chips from either source.
 */
export interface Quote {
  /** Source doc key: 'manuscript' | 'letter' | 'concept' | 'canon' | 'continuity' | … */
  doc: string;
  /** Manuscript block id (the stamped `data-block-id`), or null for galley docs. */
  blockId: string | null;
  /** Galley paragraph id (`data-pid`); absent for the manuscript. */
  pid?: string;
  /** The selected text, trimmed. */
  text: string;
}

/**
 * Hard cap on quotes on the table at once, matching the backend `MAX_QUOTES=8`.
 * Adding beyond the cap is silently refused (see `addQuote`).
 */
export const MAX_QUOTES = 8;

/**
 * Per-quote character cap, matching the backend `TableQuote` text ≤ 2000 rule
 * (a longer quote is a 422). `addQuote` TRUNCATES to this cap up front so a
 * pasted-in wall of text never round-trips to a rejected POST — the writer's
 * fragment lands, just shortened.
 */
export const MAX_QUOTE_CHARS = 2000;

/** Longest snippet rendered on a chip before it is truncated (chars). */
export const SNIPPET_MAX = 90;

// The five galley docs share ONE label table (galley/docLabels.ts) so the tab
// strip and the table's chips/cites can't drift. Re-exported here because table
// code imports `docLabel` widely from `./quotes`.
export { docLabel } from '../galley/docLabels';

/**
 * Truncate quote text to the backend's per-quote cap, INCLUDING the trailing
 * ellipsis, so the result is never longer than `max` (text at or under the cap
 * is returned untouched). Keeps a "bring a passage" gesture from ever tripping
 * the 422.
 */
export function capQuoteText(text: string, max: number = MAX_QUOTE_CHARS): string {
  if (text.length <= max) return text;
  return `${text.slice(0, max - 1)}…`;
}

/** Two quotes are "the same" when doc + identity (blockId/pid) + text all match. */
export function sameQuote(a: Quote, b: Quote): boolean {
  return (
    a.doc === b.doc &&
    a.blockId === b.blockId &&
    (a.pid ?? null) === (b.pid ?? null) &&
    a.text === b.text
  );
}

/**
 * Pure reducer for adding a quote to the table. Returns a NEW array on a real
 * change; returns the SAME array reference (a no-op) when the quote is a
 * duplicate or the table is already at the cap — so a caller can cheaply detect
 * "refused" by identity. Silent refusal is the chosen cap behaviour (the tray
 * simply stops growing at 8); the toolbar never renders a dead "add" either way.
 */
export function addQuote(quotes: Quote[], quote: Quote, max: number = MAX_QUOTES): Quote[] {
  // Cap the text FIRST so dedup + cap checks (and the stored quote) all see the
  // truncated fragment — a re-drag of the same passage still dedupes cleanly.
  const capped =
    quote.text.length > MAX_QUOTE_CHARS ? { ...quote, text: capQuoteText(quote.text) } : quote;
  if (quotes.some((q) => sameQuote(q, capped))) return quotes; // duplicate — refuse
  if (quotes.length >= max) return quotes; // at cap — refuse
  return [...quotes, capped];
}

/**
 * Remove exactly the quotes that just rode on a posted turn, matching by value
 * (`sameQuote`) rather than clearing the whole tray. A chip the writer added
 * DURING the in-flight post is not in `sent`, so it survives — its words are
 * never silently dropped by a wholesale `[]`.
 */
export function removeSentQuotes(quotes: Quote[], sent: Quote[]): Quote[] {
  if (sent.length === 0) return quotes;
  return quotes.filter((q) => !sent.some((s) => sameQuote(s, q)));
}

/**
 * Truncate a quote to a chip-sized snippet, matching the prototype: text longer
 * than `max` is cut to `max - 2` chars and gets an ellipsis; shorter text is
 * returned trimmed and untouched.
 */
export function snippet(text: string, max: number = SNIPPET_MAX): string {
  const t = text.trim();
  return t.length > max ? `${t.slice(0, max - 2).trimEnd()}…` : t;
}
