/**
 * findMatches — the pure search primitive shared by every pane (GW3 Phase 4).
 *
 * ONE substring scanner behind every find surface: the ProseMirror decoration
 * plugin (searchPlugin.ts — driving BOTH writable editors, manuscript + concept,
 * as of GW3.3), and the CSS-highlight find over the read-only docs + the
 * conversation (useDomFind.ts). Keeping the match rules in one pure, well-tested
 * function is what makes "count in the bar" agree with "highlight on the page"
 * everywhere.
 *
 * Rules (locked by findMatches.test.ts):
 *   · empty query → zero matches (never "every position");
 *   · case-insensitive by default, case-sensitive when asked;
 *   · whole-word gates a match on non-word chars either side of the span;
 *   · matches never OVERLAP — the scan advances past each accepted match, so
 *     "aa" in "aaaa" is two matches at 0 and 2, not three.
 *
 * OFFSET CORRECTNESS (H1): the scan runs a literal RegExp over the ORIGINAL
 * `text`, never over `text.toLowerCase()`. Case-folding can CHANGE a string's
 * length ('İ'.toLowerCase() is two code units), so indexing a lowercased copy
 * drifts every later offset — corrupting replaces and overrunning block ends.
 * Case-insensitive search therefore uses the regex `i` flag (simple Unicode
 * case folding, the standard find-bar behaviour: "i" no longer matches "İ").
 */

/** Search modifiers a caller toggles in the bar. */
export interface SearchOptions {
  caseSensitive: boolean;
  wholeWord: boolean;
}

/** A half-open match span [start, end) into the scanned string. */
export interface MatchRange {
  start: number;
  end: number;
}

/**
 * A "word char" for whole-word boundary tests: any Unicode letter or number, or
 * an underscore. Everything else (space, punctuation, start/end of string) is a
 * boundary. Uses the `u` flag so accented letters and other scripts count.
 */
const WORD_CHAR = /[\p{L}\p{N}_]/u;

function isWordChar(ch: string | undefined): boolean {
  return ch !== undefined && WORD_CHAR.test(ch);
}

/**
 * True when [start, end) sits on word boundaries in `text` — the char before
 * `start` and the char at `end` are both non-word (or the string edge).
 */
function isWholeWord(text: string, start: number, end: number): boolean {
  return !isWordChar(text[start - 1]) && !isWordChar(text[end]);
}

/** Escape a user query so a RegExp matches it as a literal string. */
export function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * Every non-overlapping occurrence of `query` in `text` under `opts`, in order.
 * An empty query yields none. The scan runs against the ORIGINAL text (never a
 * case-folded copy) so offsets never drift, and boundaries are computed against
 * that same original text.
 */
export function findMatches(text: string, query: string, opts: SearchOptions): MatchRange[] {
  if (query.length === 0 || text.length === 0) return [];

  const re = new RegExp(escapeRegExp(query), opts.caseSensitive ? 'gu' : 'giu');
  const ranges: MatchRange[] = [];

  // A global regex over the original text: iterating yields non-overlapping
  // matches (lastIndex advances to each match's end), so "aa" in "aaaa" is two
  // matches, not three — the same rule the old index-scan enforced.
  for (const m of text.matchAll(re)) {
    if (m.index === undefined) continue;
    const start = m.index;
    const end = start + m[0].length;
    // Zero-width guard: a no-op for a literal non-empty query, but it keeps a
    // pathological empty match from producing a bogus span.
    if (end === start) continue;
    if (!opts.wholeWord || isWholeWord(text, start, end)) {
      ranges.push({ start, end });
    }
  }
  return ranges;
}

// --- shared count/index helpers (M: one copy behind every engine) ----------

/**
 * Wrap `i + dir` into [0, len). Returns -1 for an empty set. The single stepper
 * behind every next/prev in the search engines (searchPlugin, useDomFind), so
 * wrap-around behaviour can never drift between panes.
 */
export function wrapIndex(i: number, dir: number, len: number): number {
  if (len === 0) return -1;
  return (((i + dir) % len) + len) % len;
}

/** The shape the SearchBar renders: 1-based position + totals. */
export interface SearchCountShape {
  /** 1-based index of the active match; 0 when there are none. */
  current: number;
  /** Total real matches (uncapped) — the "N" in "k of N". */
  total: number;
  /** True when more matches exist than are decorated/painted (total > shown). */
  capped: boolean;
}

/**
 * Build the SearchBar count from a 0-based index, the uncapped total, and the
 * number actually painted (`shown`). `capped` is `total > shown` — engines with
 * no paint budget (the textarea concept search) pass `shown === total`.
 */
export function toSearchCount(index: number, total: number, shown: number): SearchCountShape {
  return {
    current: index < 0 ? 0 : index + 1,
    total,
    capped: total > shown,
  };
}
