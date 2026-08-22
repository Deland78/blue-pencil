/**
 * useDomFind — find-only highlighting over a read-only container (GW3 P4, T13).
 *
 * The three read-only galley docs (Letter, Continuity, Canon Book) and the
 * conversation can't be edited, so their search never mutates the DOM — wrapping
 * text nodes in <mark> would fight React's reconciliation. Instead this hook
 * paints with the CSS Custom Highlight API: it walks the container's text nodes,
 * builds Ranges for each match (across inline-element boundaries), and registers
 * them under `CSS.highlights` ('bp-find' for all, 'bp-find-current' for the
 * active one — styled in theme.css). Highlights are an overlay: zero nodes added.
 *
 * FALLBACK (feature-detected): where `CSS.highlights` is unavailable (jsdom, old
 * Safari), we never create ranges — we scroll the current match into view and
 * toggle a temporary outline CLASS on its nearest element (a className flip, not
 * a node insertion), moving it as the writer steps through matches and clearing
 * it on close. The match MATH (ranges, counts) is identical on both paths.
 */
import { useCallback, useMemo, useRef } from 'react';
import { findMatches, wrapIndex, toSearchCount, type SearchOptions } from './findMatches';
import { SEARCH_MATCH_CAP, type SearchCount } from './searchPlugin';

/**
 * The DEFAULT CSS ::highlight() names (must match the theme.css rules). Each
 * useDomFind instance derives its two registry names from `highlightName` (K7):
 * `${highlightName}` and `${highlightName}-current`. Two instances on screen at
 * once (galley find + table find) MUST pass distinct names, or they overwrite
 * each other's entries in the single global `CSS.highlights` registry.
 */
export const FIND_HIGHLIGHT = 'bp-find';
export const FIND_HIGHLIGHT_CURRENT = 'bp-find-current';
/** The fallback outline class toggled on the current match's element. */
export const FIND_FALLBACK_CLASS = 'bp-find-fallback-current';

/**
 * Inline element tags — everything else is treated as block-level for the
 * paragraph-fusion guard (H2). A generic display lookup (getComputedStyle) is
 * unreliable under jsdom, so this explicit set keeps the match math identical
 * across the browser and the test environment.
 */
const INLINE_TAGS = new Set([
  'A', 'ABBR', 'B', 'BDI', 'BDO', 'BR', 'CITE', 'CODE', 'DATA', 'DFN', 'EM',
  'FONT', 'I', 'KBD', 'LABEL', 'MARK', 'OUTPUT', 'Q', 'RP', 'RT', 'RUBY', 'S',
  'SAMP', 'SMALL', 'SPAN', 'STRONG', 'SUB', 'SUP', 'TIME', 'U', 'VAR', 'WBR',
]);

/**
 * The nearest block-level ancestor of `node` within `root` (root itself when the
 * text sits in only inline wrappers). Two text runs under DIFFERENT block boxes
 * are on different lines and must not fuse into one match.
 */
function blockAncestor(node: Node, root: Node): Node {
  let el: Node | null = node.parentNode;
  while (el && el !== root) {
    if (el.nodeType === Node.ELEMENT_NODE && !INLINE_TAGS.has((el as Element).tagName)) {
      return el;
    }
    el = el.parentNode;
  }
  return root;
}

/** True when the browser can paint overlay highlights (no DOM mutation). */
export function highlightApiSupported(): boolean {
  return (
    typeof CSS !== 'undefined' &&
    'highlights' in CSS &&
    typeof (globalThis as { Highlight?: unknown }).Highlight === 'function'
  );
}

interface TextSpan {
  node: Text;
  /** Global offset of this node's first char in the concatenated text. */
  start: number;
}

/**
 * Concatenate all text nodes under `root` with a global-offset map. A synthetic
 * '\n' is inserted whenever the block-level ancestor changes between two text
 * runs (H2) so cross-paragraph fusion can't invent matches ("end"</p><p>"game"
 * is not "endgame"). The '\n' is added to `text` BEFORE the next span is pushed,
 * so every span's offset already skips it — the '\n' is owned by no span and no
 * real match can include it (queries strip '\n' at entry).
 */
function collectText(root: Node): { text: string; spans: TextSpan[] } {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const spans: TextSpan[] = [];
  let text = '';
  let prevBlock: Node | null = null;
  let n = walker.nextNode();
  while (n) {
    const t = n as Text;
    const block = blockAncestor(t, root);
    if (prevBlock !== null && block !== prevBlock) text += '\n';
    spans.push({ node: t, start: text.length });
    text += t.data;
    prevBlock = block;
    n = walker.nextNode();
  }
  return { text, spans };
}

/** Resolve a global offset to a (text node, local offset) position. */
function locate(spans: TextSpan[], offset: number): { node: Text; offset: number } | null {
  for (const s of spans) {
    if (offset <= s.start + s.node.data.length) {
      return { node: s.node, offset: offset - s.start };
    }
  }
  const last = spans[spans.length - 1];
  return last ? { node: last.node, offset: last.node.data.length } : null;
}

/**
 * Build DOM Ranges (capped) for every match of `query` in `root`, plus the
 * uncapped `total`. Pure w.r.t. the hook — exported for range-math tests.
 */
export function buildFindRanges(
  root: Node,
  query: string,
  opts: SearchOptions,
  cap: number = SEARCH_MATCH_CAP,
): { ranges: Range[]; total: number } {
  // Strip newlines from the query (H2): the collected text uses '\n' as a
  // synthetic block separator that owns no span, so a query can never match it.
  const needle = query.replace(/\n/g, '');
  if (needle.length === 0) return { ranges: [], total: 0 };
  const { text, spans } = collectText(root);
  const matches = findMatches(text, needle, opts);
  const ranges: Range[] = [];
  for (const m of matches) {
    if (ranges.length >= cap) break;
    const s = locate(spans, m.start);
    const e = locate(spans, m.end);
    if (!s || !e) continue;
    const range = document.createRange();
    range.setStart(s.node, s.offset);
    range.setEnd(e.node, e.offset);
    ranges.push(range);
  }
  return { ranges, total: matches.length };
}

function nearestElement(range: Range): HTMLElement | null {
  const c = range.startContainer;
  const el = c.nodeType === Node.TEXT_NODE ? c.parentElement : (c as HTMLElement);
  return el ?? null;
}

/** Per-re-apply flags (K2): keep the active index / suppress the scroll. */
export interface DomFindApplyOptions {
  /** Keep the current match index (clamped) instead of resetting to 0. */
  preserveIndex?: boolean;
  /** Suppress scrollIntoView on the current match (a background re-apply). */
  skipScroll?: boolean;
}

/** Construction options for a useDomFind instance. */
export interface UseDomFindOptions {
  /**
   * The base CSS ::highlight() name for this instance (K7). Its two registry
   * entries are `${highlightName}` and `${highlightName}-current`. Defaults to
   * 'bp-find'; distinct instances (galley vs table) MUST pass distinct names.
   */
  highlightName?: string;
}

export interface DomFindApi {
  /** Whether overlay highlights are available (false → the outline fallback). */
  readonly supported: boolean;
  setQuery(query: string, opts: SearchOptions, applyOpts?: DomFindApplyOptions): SearchCount;
  next(): SearchCount;
  prev(): SearchCount;
  clear(): void;
}

/**
 * Drive find-only highlighting over the element in `containerRef`. Returns an
 * imperative API the pane's SearchBar wiring calls; every method returns the
 * fresh count so the caller can render "k of N" without a second read.
 */
export function useDomFind(
  containerRef: React.RefObject<HTMLElement | null>,
  options?: UseDomFindOptions,
): DomFindApi {
  const supported = useMemo(() => highlightApiSupported(), []);
  const rangesRef = useRef<Range[]>([]);
  const totalRef = useRef(0);
  const indexRef = useRef(-1);
  const outlinedRef = useRef<HTMLElement | null>(null);

  // This instance's two highlight-registry names (K7). Stable across renders so
  // the memoized callbacks below don't churn when `options` is a fresh literal.
  const baseName = options?.highlightName ?? FIND_HIGHLIGHT;
  const nameAll = useMemo(() => baseName, [baseName]);
  const nameCurrent = useMemo(() => `${baseName}-current`, [baseName]);

  const count = useCallback(
    (): SearchCount => toSearchCount(indexRef.current, totalRef.current, rangesRef.current.length),
    [],
  );

  const clearFallbackOutline = useCallback(() => {
    if (outlinedRef.current) {
      outlinedRef.current.classList.remove(FIND_FALLBACK_CLASS);
      outlinedRef.current = null;
    }
  }, []);

  const clear = useCallback(() => {
    rangesRef.current = [];
    totalRef.current = 0;
    indexRef.current = -1;
    if (supported) {
      const reg = (CSS as unknown as { highlights: Map<string, unknown> }).highlights;
      reg.delete(nameAll);
      reg.delete(nameCurrent);
    } else {
      clearFallbackOutline();
    }
  }, [supported, clearFallbackOutline, nameAll, nameCurrent]);

  const render = useCallback(
    (skipScroll = false) => {
      const ranges = rangesRef.current;
      const idx = indexRef.current;
      const current = idx >= 0 ? ranges[idx] : undefined;

      if (supported) {
        const reg = (CSS as unknown as { highlights: Map<string, unknown> }).highlights;
        const HL = (globalThis as unknown as { Highlight: new (...r: Range[]) => unknown }).Highlight;
        if (ranges.length > 0) reg.set(nameAll, new HL(...ranges));
        else reg.delete(nameAll);
        if (current) reg.set(nameCurrent, new HL(current));
        else reg.delete(nameCurrent);
      } else {
        // No DOM mutation beyond a className flip on an existing element.
        clearFallbackOutline();
        if (current) {
          const el = nearestElement(current);
          if (el) {
            el.classList.add(FIND_FALLBACK_CLASS);
            outlinedRef.current = el;
          }
        }
      }
      if (current && !skipScroll) nearestElement(current)?.scrollIntoView({ block: 'center' });
    },
    [supported, clearFallbackOutline, nameAll, nameCurrent],
  );

  const setQuery = useCallback(
    (query: string, opts: SearchOptions, applyOpts?: DomFindApplyOptions): SearchCount => {
      const root = containerRef.current;
      // Strip newlines at entry (H2) so a '\n'-only query reads as empty.
      const needle = query.replace(/\n/g, '');
      if (!root || needle.length === 0) {
        clear();
        return count();
      }
      const { ranges, total } = buildFindRanges(root, needle, opts);
      const prevIndex = indexRef.current;
      rangesRef.current = ranges;
      totalRef.current = total;
      // K2: preserveIndex keeps the writer on (roughly) the same match across a
      // background re-apply — clamp the old index into the new set — instead of
      // yanking back to the first match.
      indexRef.current =
        ranges.length === 0
          ? -1
          : applyOpts?.preserveIndex
            ? Math.min(Math.max(prevIndex, 0), ranges.length - 1)
            : 0;
      render(applyOpts?.skipScroll);
      return count();
    },
    [containerRef, clear, count, render],
  );

  const step = useCallback(
    (dir: 1 | -1): SearchCount => {
      const len = rangesRef.current.length;
      if (len === 0) return count();
      indexRef.current = wrapIndex(indexRef.current, dir, len);
      render();
      return count();
    },
    [count, render],
  );

  const next = useCallback(() => step(1), [step]);
  const prev = useCallback(() => step(-1), [step]);

  // A STABLE API object: callers put this in effect/callback deps (TablePane's
  // re-search effect), so a fresh object each render would loop them.
  return useMemo(
    () => ({ supported, setQuery, next, prev, clear }),
    [supported, setQuery, next, prev, clear],
  );
}
