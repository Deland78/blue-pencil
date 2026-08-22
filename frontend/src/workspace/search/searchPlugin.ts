/**
 * searchPlugin — the manuscript find-&-replace decoration layer (GW3 Phase 4).
 *
 * Mirrors the review-anchor plugin pattern (ManuscriptEditor `anchorPluginKey`,
 * see anchors.ts): a PluginKey-scoped DecorationSet pushed in via meta, that
 * follows the writer's typing. Search differs from anchors in that its matches
 * are cheap to recompute, so instead of mapping decorations through edits we
 * RECOMPUTE from the live doc whenever the query is active and the doc changes —
 * the highlight count then never drifts from the text.
 *
 * Coordinate model (identical to anchors.ts): the strict manuscript schema has
 * only text inside each textblock, so a match [start,end) in a block's
 * `textContent` maps 1:1 to ProseMirror positions `contentStart+start .. +end`,
 * where `contentStart = blockPos + 1`. A match never spans blocks — correct for
 * a manuscript search.
 *
 * The decoration set is capped at SEARCH_MATCH_CAP so a pathological query can't
 * paint tens of thousands of spans; the honest ">300 of N" notice lives in the
 * SearchBar and reads `total` off this state. Replace-all does NOT read the
 * capped set — it recomputes every range uncapped (computeDocMatches with no
 * cap) so it never silently leaves matches 301+ unreplaced.
 */
import { Plugin, PluginKey, type EditorState, type Transaction } from '@tiptap/pm/state';
import type { Node as PMNode } from '@tiptap/pm/model';
import { Decoration, DecorationSet } from '@tiptap/pm/view';
import { findMatches, wrapIndex, toSearchCount, type SearchOptions } from './findMatches';

/** The plugin key the ManuscriptEditor drives search through. */
export const searchPluginKey = new PluginKey<SearchPluginState>('bpSearch');

/** Highlight-all ceiling (DM5 ">300 — showing first 300 of N"). */
export const SEARCH_MATCH_CAP = 300;

/** A live query: the string plus its modifiers. Null = search closed/cleared. */
export interface SearchQuery extends SearchOptions {
  query: string;
}

/** What the SearchBar renders: the 1-based position and total match count. */
export interface SearchCount {
  /** 1-based index of the active match; 0 when there are no matches. */
  current: number;
  /** Total real matches (uncapped) — the "N" in "k of N". */
  total: number;
  /** True when more matches exist than are decorated (total > cap). */
  capped: boolean;
}

/** A resolved match as ProseMirror document positions. */
export interface DocMatch {
  from: number;
  to: number;
}

interface SearchPluginState {
  query: SearchQuery | null;
  /** Decorated matches (capped at SEARCH_MATCH_CAP), in document order. */
  matches: DocMatch[];
  /** Total real matches, uncapped. */
  total: number;
  /** 0-based index into `matches`; -1 when there are none. */
  currentIndex: number;
  decorations: DecorationSet;
}

const EMPTY_STATE: SearchPluginState = {
  query: null,
  matches: [],
  total: 0,
  currentIndex: -1,
  decorations: DecorationSet.empty,
};

type SearchMeta =
  | { kind: 'set'; query: SearchQuery | null }
  | { kind: 'step'; dir: 1 | -1 }
  | { kind: 'clear' }
  /**
   * G1: dispatched ON the replace transaction itself (docChanged) — after the
   * edit lands, set the active match to the FIRST one at-or-after `at` (the PM
   * position just past the inserted replacement), wrapping to 0 if none. This is
   * what stops "cat"→"cats" from re-landing on the replacement and letting a
   * second Replace produce "catss".
   */
  | { kind: 'replaced'; at: number };

/**
 * Compute the manuscript's match ranges (as PM positions) for `query`. Walks
 * every textblock and scans its text with the shared `findMatches`. `cap` bounds
 * the returned ranges (decoration set); `total` is always the uncapped count so
 * the ">300 of N" notice is honest. Pass `cap: Infinity` for replace-all.
 */
export function computeDocMatches(
  doc: PMNode,
  query: SearchQuery,
  cap: number = SEARCH_MATCH_CAP,
): { matches: DocMatch[]; total: number } {
  const matches: DocMatch[] = [];
  let total = 0;
  if (query.query.length === 0) return { matches, total };

  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true;
    const ranges = findMatches(node.textContent, query.query, {
      caseSensitive: query.caseSensitive,
      wholeWord: query.wholeWord,
    });
    const contentStart = pos + 1;
    for (const r of ranges) {
      total += 1;
      if (matches.length < cap) {
        matches.push({ from: contentStart + r.start, to: contentStart + r.end });
      }
    }
    return false; // a textblock's inline children never carry another textblock
  });
  return { matches, total };
}

/**
 * First index in `matches` whose `from` is >= `pos`; wraps to 0 when none is
 * at-or-after (so the active match never rests on the just-inserted replacement
 * when other matches exist). -1 for an empty set.
 */
function indexAtOrAfter(matches: DocMatch[], pos: number): number {
  if (matches.length === 0) return -1;
  for (let i = 0; i < matches.length; i += 1) {
    if (matches[i].from >= pos) return i;
  }
  return 0; // wrap
}

/**
 * G2: after a writer edit, keep the active match pinned to the SAME textual
 * occurrence rather than a bare array index. Map the old current match's `from`
 * through the edit, then find that position in the new match array: an exact
 * hit means the occurrence survived; otherwise the first match at-or-after it;
 * clamping the old index only as a last resort.
 */
function relocateIndex(matches: DocMatch[], mappedFrom: number, fallbackIndex: number): number {
  if (matches.length === 0) return -1;
  const exact = matches.findIndex((m) => m.from === mappedFrom);
  if (exact !== -1) return exact;
  for (let i = 0; i < matches.length; i += 1) {
    if (matches[i].from >= mappedFrom) return i;
  }
  return Math.min(Math.max(fallbackIndex, 0), matches.length - 1);
}

/** Build the decoration set: every match, the active one flagged distinctly. */
function buildDecorations(doc: PMNode, matches: DocMatch[], currentIndex: number): DecorationSet {
  if (matches.length === 0) return DecorationSet.empty;
  const decos = matches.map((m, i) =>
    Decoration.inline(
      m.from,
      m.to,
      { class: i === currentIndex ? 'bp-search-match bp-search-current' : 'bp-search-match' },
      { bpSearch: true },
    ),
  );
  return DecorationSet.create(doc, decos);
}

/** Recompute the whole state for `query` against `doc`, keeping a clamped index. */
function recompute(
  doc: PMNode,
  query: SearchQuery,
  desiredIndex: number,
): SearchPluginState {
  const { matches, total } = computeDocMatches(doc, query);
  const currentIndex = matches.length === 0 ? -1 : Math.min(Math.max(desiredIndex, 0), matches.length - 1);
  return {
    query,
    matches,
    total,
    currentIndex,
    decorations: buildDecorations(doc, matches, currentIndex),
  };
}

/** The ProseMirror plugin — registered once by ManuscriptEditor. */
export function searchPlugin(): Plugin<SearchPluginState> {
  return new Plugin<SearchPluginState>({
    key: searchPluginKey,
    state: {
      init: () => EMPTY_STATE,
      apply(tr: Transaction, value: SearchPluginState, _old, newState): SearchPluginState {
        const meta = tr.getMeta(searchPluginKey) as SearchMeta | undefined;

        if (meta) {
          if (meta.kind === 'clear' || (meta.kind === 'set' && meta.query === null)) {
            return EMPTY_STATE;
          }
          if (meta.kind === 'set' && meta.query) {
            return recompute(newState.doc, meta.query, 0);
          }
          if (meta.kind === 'step') {
            if (!value.query || value.matches.length === 0) return value;
            const currentIndex = wrapIndex(value.currentIndex, meta.dir, value.matches.length);
            return {
              ...value,
              currentIndex,
              decorations: buildDecorations(newState.doc, value.matches, currentIndex),
            };
          }
          if (meta.kind === 'replaced') {
            // The replace transaction (docChanged) carries this meta. Rescan the
            // new doc and land on the first match at-or-after the replacement's
            // end — advancing past what we just inserted (G1).
            if (!value.query) return value;
            const { matches, total } = computeDocMatches(newState.doc, value.query);
            const currentIndex = indexAtOrAfter(matches, meta.at);
            return {
              query: value.query,
              matches,
              total,
              currentIndex,
              decorations: buildDecorations(newState.doc, matches, currentIndex),
            };
          }
        }

        // No meta: a writer edit under an active query re-runs the scan so the
        // highlights + count follow the typing. Instead of keeping a bare array
        // index (which would silently retarget when the writer types an EARLIER
        // occurrence), pin to the same textual occurrence via the mapping (G2).
        if (tr.docChanged && value.query) {
          const { matches, total } = computeDocMatches(newState.doc, value.query);
          const oldCurrent =
            value.currentIndex >= 0 ? value.matches[value.currentIndex] : undefined;
          const currentIndex =
            oldCurrent && matches.length > 0
              ? relocateIndex(matches, tr.mapping.map(oldCurrent.from, 1), value.currentIndex)
              : matches.length === 0
                ? -1
                : Math.min(Math.max(value.currentIndex, 0), matches.length - 1);
          return {
            query: value.query,
            matches,
            total,
            currentIndex,
            decorations: buildDecorations(newState.doc, matches, currentIndex),
          };
        }
        return value;
      },
    },
    props: {
      decorations(state: EditorState) {
        return searchPluginKey.getState(state)?.decorations ?? DecorationSet.empty;
      },
    },
  });
}

// --- imperative helpers the ManuscriptEditor handle calls ------------------

/** The 1-based count the SearchBar shows for a plugin state. */
export function readSearchCount(state: EditorState): SearchCount {
  const s = searchPluginKey.getState(state);
  if (!s || s.query === null) return { current: 0, total: 0, capped: false };
  return toSearchCount(s.currentIndex, s.total, s.matches.length);
}

/** The active match range (PM positions), or null when there is none. */
export function currentMatch(state: EditorState): DocMatch | null {
  const s = searchPluginKey.getState(state);
  if (!s || s.currentIndex < 0) return null;
  return s.matches[s.currentIndex] ?? null;
}

/** The live query on a plugin state (null when search is closed). */
export function activeQuery(state: EditorState): SearchQuery | null {
  return searchPluginKey.getState(state)?.query ?? null;
}
