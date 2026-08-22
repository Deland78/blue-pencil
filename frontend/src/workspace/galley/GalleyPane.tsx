/**
 * GalleyPane (GW3 Phase 1, Task 5) — the document switcher on the writer's desk.
 *
 * The galley is a stack of five documents sharing one paper surface: the
 * MANUSCRIPT (the writer's pen, a live TipTap editor passed in as children), the
 * editable CONCEPT, and three read-only reads — the editor's LETTER, the
 * CONTINUITY report, and the CANON BOOK. A mono small-caps tab strip switches
 * between them; the active tab wears a blue-pencil underline.
 *
 * Load-bearing invariant (why the manuscript is `children`, not a tab-mounted
 * component): the editor stays MOUNTED the whole time and is merely HIDDEN
 * (display:none) when another document is active — never unmounted. That keeps
 * its autosave pipeline, staleness token, blockId stamps, and anchor
 * decorations alive across a switch, so a round-trip away and back loses no
 * edit and no cursor. Two consequences we honor here:
 *   1. On leaving the manuscript we FLUSH its autosave (a hidden editor can't
 *      lose a pending debounce that way).
 *   2. TipTap's position APIs (coordsAtPos, scroll-to-decoration) throw against
 *      a display:none subtree — so nothing here drives scroll/positioning into
 *      the manuscript while it is not the active tab. The only position call in
 *      the editor (scrollToIssue) is reachable solely from a click on a visible
 *      anchor, which by construction can't happen while the manuscript is
 *      hidden.
 */
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from 'react';
import type { ReviewDetail } from '../api';
import { DOC_LABELS, type GalleyDoc } from './docLabels';
import { LetterDoc } from './LetterDoc';
import { ContinuityDoc } from './ContinuityDoc';
import { CanonBookDoc } from './CanonBookDoc';
import { OutlineEditor } from './OutlineEditor';
import { ConceptDocEditor, type ConceptDocEditorHandle } from '../ConceptDocEditor';
import { SearchBar } from '../search/SearchBar';
import { useDomFind } from '../search/useDomFind';
import type { SearchCount } from '../search/searchPlugin';
import type { ManuscriptSearchHandle } from '../ManuscriptEditor';

export type { GalleyDoc };

/**
 * The uniform find-&-replace controller the SearchBar drives, adapted from each
 * doc's native engine: the manuscript decoration plugin, the concept editor's
 * search plugin, and the read-only docs' CSS-highlight find. `writable` gates the
 * replace row (Manuscript + Concept only).
 */
interface GalleySearchController {
  writable: boolean;
  setQuery(query: string, opts: { caseSensitive: boolean; wholeWord: boolean }): SearchCount;
  next(): SearchCount;
  prev(): SearchCount;
  clear(): void;
  replaceCurrent?(replacement: string): SearchCount;
  replaceAll?(
    replacement: string,
  ): Promise<{ ok: boolean; error?: string; count?: SearchCount; notice?: string }>;
}

/** Docs whose search offers Replace (writer-holds-the-pen; spec §5). */
const WRITABLE_DOCS = new Set<GalleyDoc>(['manuscript', 'concept']);
/** Human scope names for the SearchBar's accessible label. */
const SEARCH_SCOPE: Readonly<Record<GalleyDoc, string>> = {
  manuscript: 'the Manuscript',
  outline: 'the Outline',
  concept: 'the Concept',
  letter: "the Editor's Letter",
  continuity: 'Continuity',
  canon: 'the Canon',
};

/** Tab order over the galley docs; labels come from the shared DOC_LABELS. The
 *  Outline sits between Manuscript and Concept (UAT #11 — "between manuscript tab
 *  and concept tab"). Canon precedes Continuity (GW3.6 UAT 13 — swap the pair). */
const TAB_ORDER: ReadonlyArray<GalleyDoc> = [
  'manuscript',
  'outline',
  'concept',
  'letter',
  'canon',
  // 'continuity' tab removed (UAT #11) — the doc, citation routing and crosscheck
  // plumbing stay intact so it's restorable by re-adding this entry.
];

/** ARIA wiring: a tab and its panel reference each other by stable ids. */
const tabDomId = (doc: GalleyDoc) => `bp-galley-tab-${doc}`;
const panelDomId = (doc: GalleyDoc) => `bp-galley-panel-${doc}`;

export interface GalleyPaneProps {
  projectId: string;
  /**
   * The active document — CONTROLLED by WorkspacePage so History-restore can
   * force the manuscript to the front before applying blocks (TipTap position
   * APIs throw against a display:none subtree).
   */
  activeDoc: GalleyDoc;
  /** Request a document switch (tab click or keyboard). */
  onActiveDocChange: (doc: GalleyDoc) => void;
  /** The latest review — feeds the Letter doc (letter_md + scores + the plan). */
  review: ReviewDetail | null;
  /** Whether the review fetch is still in flight (drives the docs' loading state). */
  reviewLoading: boolean;
  /** An honest review-fetch failure message (drives the docs' error state). */
  reviewError: string | null;
  /** Re-run the review load — the Letter doc's error-state Retry. */
  reviewRetry: () => void;
  /**
   * Settle the MANUSCRIPT's pending autosave. Called when the writer switches
   * AWAY from the manuscript so a hidden editor's debounce can't strand a
   * keystroke. Resolves true when the current text reached the server. (The
   * concept's symmetric flush rides `conceptEditorRef` — the galley mounts that
   * editor itself, so it flushes it directly rather than through a prop.)
   */
  flushEditor: () => Promise<boolean>;
  /**
   * The manuscript's find-&-replace handle (owned by WorkspacePage's editor
   * ref). A getter, not the handle itself, because the editor mounts after the
   * galley and the ref is null until then. Returns null before it's ready.
   */
  getManuscriptSearch: () => ManuscriptSearchHandle | null;
  /**
   * The concept editor's imperative handle, OWNED by WorkspacePage (so the
   * commit-section verb reads whole blocks through it and the History dock's
   * Concept-scope restore drives it) but ATTACHED here — the galley mounts the
   * ConceptDocEditor, so it
   * binds this ref to the instance and reads it for the concept search controller
   * and the symmetric flush. Null until the concept tab is first visited.
   */
  conceptEditorRef: RefObject<ConceptDocEditorHandle | null>;
  /**
   * Fires each time the concept editor's load resolves (fresh doc in the editor,
   * search plugin registered) — the readiness signal WorkspacePage gates a
   * Concept-scope restore on (GW3.3 §6). A load ERROR never fires it, so Restore
   * stays honestly disabled until the concept is actually applicable.
   */
  onConceptLoaded?: () => void;
  /**
   * GW 3.4 PR 2 — fire a canon crosscheck for one fact (threaded to the Canon
   * Book's per-row Crosscheck control). Undefined → the control doesn't render.
   */
  onCrosscheck?: (factId: string) => void | Promise<void>;
  /** The manuscript subtree (the paper sheet + the live editor). Always mounted. */
  children: ReactNode;
}

/**
 * Imperative surface: a PROGRAMMATIC flip (a citation-chip jump) must go through
 * the SAME `switchTo` a tab click uses, so it marks the target VISITED (lazy-mount
 * semantics hold — the doc stays mounted after you flip away) and flushes the
 * editor when leaving the manuscript. gotoCite drives this inside flushSync.
 */
export interface GalleyPaneHandle {
  switchTo: (doc: GalleyDoc) => void;
  /** Open the search bar for the active galley doc (Ctrl+F → galley, Task 14). */
  openSearch: () => void;
  /** Re-focus the already-open search input (a second Ctrl+F). */
  focusSearch: () => void;
  /** True while the galley search bar is open (WorkspacePage's scoping check). */
  isSearchOpen: () => boolean;
  /**
   * Push a fresh manuscript match count in — the manuscript editor reports its
   * count as the writer types / after a replace, and only the galley knows
   * whether search is open on the manuscript.
   */
  reportManuscriptCount: (count: SearchCount) => void;
}

export const GalleyPane = forwardRef<GalleyPaneHandle, GalleyPaneProps>(function GalleyPane({
  projectId,
  activeDoc,
  onActiveDocChange,
  review,
  reviewLoading,
  reviewError,
  reviewRetry,
  flushEditor,
  getManuscriptSearch,
  conceptEditorRef,
  onConceptLoaded,
  onCrosscheck,
  children,
}: GalleyPaneProps, ref) {
  // Every doc VISITED at least once stays mounted (hidden) thereafter — so a
  // read-only doc fetches ONCE and its scroll position survives every switch,
  // exactly like the manuscript. (Lazy: an unvisited doc never mounts, so we
  // don't eagerly fire all four fetches on first render.)
  const [visited, setVisited] = useState<ReadonlySet<GalleyDoc>>(
    () => new Set<GalleyDoc>(['manuscript']),
  );
  // A doc is rendered if it's been visited OR it's the (externally-forced)
  // active doc — so a restore-driven flip to a never-visited doc still renders.
  const shows = (doc: GalleyDoc) => visited.has(doc) || activeDoc === doc;

  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  // ---- search state (per-pane, GW3 Phase 4) --------------------------------
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [caseSensitive, setCaseSensitive] = useState(false);
  const [wholeWord, setWholeWord] = useState(false);
  const [count, setCount] = useState<SearchCount | null>(null);
  const [replaceNotice, setReplaceNotice] = useState<string | null>(null);
  const [focusSignal, setFocusSignal] = useState(0);
  // Panel elements for the read-only docs (letter/continuity/canon) — the find
  // container the CSS-highlight hook scans. Set the active one before searching.
  const readonlyPanels = useRef<Partial<Record<GalleyDoc, HTMLElement | null>>>({});
  const domFindContainer = useRef<HTMLElement | null>(null);
  // K7: a per-instance highlight name so the galley find never clobbers the
  // table find's CSS.highlights entries (both bars can be open at once).
  const domFind = useDomFind(domFindContainer, { highlightName: 'bp-find-galley' });

  const switchTo = useCallback(
    (doc: GalleyDoc) => {
      if (doc === activeDoc) return;
      // Leaving a WRITABLE doc: flush its autosave now so the pending debounce
      // isn't stranded on a display:none editor (fire-and-forget, symmetric §5.4).
      if (activeDoc === 'manuscript') void flushEditor();
      if (activeDoc === 'concept') void conceptEditorRef.current?.flush();
      setVisited((prev) => (prev.has(doc) ? prev : new Set([...prev, doc])));
      onActiveDocChange(doc);
    },
    [activeDoc, flushEditor, conceptEditorRef, onActiveDocChange],
  );

  // Any doc the PARENT forces active — a History restore, or WorkspacePage's
  // concept-first auto-flip (which calls setActiveDoc directly, not switchTo) — is
  // marked visited too, so it honors the same "mount once, survive switches"
  // contract as a tab click. Without this, a bare-forced doc is shown only while
  // active (via `shows`'s `activeDoc === doc` clause) and UNMOUNTS the moment the
  // writer flips away — losing scroll + undo history and refetching on return.
  // Idempotent: no re-render once the doc is already visited.
  useEffect(() => {
    setVisited((prev) => (prev.has(activeDoc) ? prev : new Set([...prev, activeDoc])));
  }, [activeDoc]);

  // ---- search controllers (one per doc, resolved from activeDoc) -----------
  // Rebuilt each call — thin adapters over each doc's stable native engine.
  const resolveController = useCallback((): GalleySearchController | null => {
    if (activeDoc === 'manuscript') {
      const h = getManuscriptSearch();
      if (!h) return null;
      return {
        writable: true,
        setQuery: h.setQuery,
        next: h.next,
        prev: h.prev,
        clear: h.clear,
        replaceCurrent: h.replaceCurrent,
        // The manuscript snapshots first + aborts on failure; its post-replace
        // count arrives via reportManuscriptCount, so none is returned here.
        // I2: a post-replace persistWarning rides through as a `notice` — the
        // replace DID apply, so it is surfaced without claiming a rollback.
        replaceAll: async (r) => {
          const out = await h.replaceAll(r);
          return out.ok ? { ok: true, notice: out.persistWarning } : { ok: false, error: out.error };
        },
      };
    }
    if (activeDoc === 'concept') {
      const h = conceptEditorRef.current?.search;
      if (!h) return null;
      return {
        writable: true,
        setQuery: h.setQuery,
        next: h.next,
        prev: h.prev,
        clear: h.clear,
        replaceCurrent: h.replaceCurrent,
        // The concept editor snapshots FIRST + aborts on failure (core-owned, the
        // §5.4 restore-point discipline the manuscript uses) — its post-replace
        // count arrives via onConceptSearchCount, so none is returned here. A
        // post-replace persistWarning rides through as a `notice` (the replace
        // DID apply, surfaced without claiming a rollback).
        replaceAll: async (r) => {
          const out = await h.replaceAll(r);
          return out.ok ? { ok: true, notice: out.persistWarning } : { ok: false, error: out.error };
        },
      };
    }
    // Read-only docs: find-only over the panel via the CSS-highlight hook.
    domFindContainer.current = readonlyPanels.current[activeDoc] ?? null;
    return {
      writable: false,
      setQuery: (q, opts) => domFind.setQuery(q, opts),
      next: () => domFind.next(),
      prev: () => domFind.prev(),
      clear: () => domFind.clear(),
    };
  }, [activeDoc, getManuscriptSearch, conceptEditorRef, domFind]);

  // Apply a query string against the active controller and reflect the count.
  const applyQuery = useCallback(
    (q: string, cs: boolean, ww: boolean) => {
      const ctrl = resolveController();
      if (!ctrl) {
        setCount(null);
        return;
      }
      const c = ctrl.setQuery(q, { caseSensitive: cs, wholeWord: ww });
      setCount(q.length === 0 ? null : c);
    },
    [resolveController],
  );

  // L: debounce the per-keystroke scan (~200ms) so a fast typist doesn't trigger
  // a full rescan+repaint on every character. Every deliberate action
  // (next/prev/replace/toggle/close) FLUSHES or CANCELS the pending scan first,
  // so it always acts on the freshest query — the debounce is efficiency-only.
  const applyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingApplyRef = useRef<{ q: string; cs: boolean; ww: boolean } | null>(null);

  const flushApply = useCallback(() => {
    if (applyTimerRef.current) {
      clearTimeout(applyTimerRef.current);
      applyTimerRef.current = null;
    }
    const p = pendingApplyRef.current;
    if (p) {
      pendingApplyRef.current = null;
      applyQuery(p.q, p.cs, p.ww);
    }
  }, [applyQuery]);

  const cancelApply = useCallback(() => {
    if (applyTimerRef.current) {
      clearTimeout(applyTimerRef.current);
      applyTimerRef.current = null;
    }
    pendingApplyRef.current = null;
  }, []);

  useEffect(
    () => () => {
      if (applyTimerRef.current) clearTimeout(applyTimerRef.current);
    },
    [],
  );

  const onQueryChange = useCallback(
    (q: string) => {
      setQuery(q); // controlled input stays responsive
      setReplaceNotice(null);
      // Clearing is immediate (nothing to wait for); typing debounces the scan.
      if (q.length === 0) {
        cancelApply();
        applyQuery(q, caseSensitive, wholeWord);
        return;
      }
      pendingApplyRef.current = { q, cs: caseSensitive, ww: wholeWord };
      if (applyTimerRef.current) clearTimeout(applyTimerRef.current);
      applyTimerRef.current = setTimeout(flushApply, 200);
    },
    [applyQuery, caseSensitive, wholeWord, cancelApply, flushApply],
  );

  // Toggles compute the next value, setState, then apply OUTSIDE the updater
  // (L: no side effect inside a setState callback — StrictMode double-invokes
  // those). They cancel any pending debounced scan and apply immediately.
  const onToggleCase = useCallback(() => {
    const nextVal = !caseSensitive;
    setCaseSensitive(nextVal);
    cancelApply();
    applyQuery(query, nextVal, wholeWord);
  }, [caseSensitive, wholeWord, query, applyQuery, cancelApply]);

  const onToggleWholeWord = useCallback(() => {
    const nextVal = !wholeWord;
    setWholeWord(nextVal);
    cancelApply();
    applyQuery(query, caseSensitive, nextVal);
  }, [wholeWord, caseSensitive, query, applyQuery, cancelApply]);

  const onNext = useCallback(() => {
    flushApply(); // act on the freshest query, not a scan still in the debounce
    const c = resolveController()?.next();
    if (c) setCount(c);
  }, [flushApply, resolveController]);

  const onPrev = useCallback(() => {
    flushApply();
    const c = resolveController()?.prev();
    if (c) setCount(c);
  }, [flushApply, resolveController]);

  const onReplaceCurrent = useCallback(
    (replacement: string) => {
      flushApply();
      const c = resolveController()?.replaceCurrent?.(replacement);
      if (c) setCount(c);
    },
    [flushApply, resolveController],
  );

  const onReplaceAll = useCallback(
    async (replacement: string) => {
      flushApply();
      const ctrl = resolveController();
      const res = await ctrl?.replaceAll?.(replacement);
      if (!res) return;
      if (res.count) setCount(res.count);
      // I2: on success, still surface a persist warning (notice) if the replace
      // applied but the save didn't land — the copy must NOT imply a rollback.
      setReplaceNotice(res.ok ? res.notice ?? null : res.error ?? 'The replace couldn’t complete.');
    },
    [flushApply, resolveController],
  );

  const closeSearch = useCallback(() => {
    cancelApply();
    resolveController()?.clear();
    setSearchOpen(false);
    setQuery('');
    setCount(null);
    setReplaceNotice(null);
  }, [cancelApply, resolveController]);

  const openSearch = useCallback(() => {
    setSearchOpen(true);
    setFocusSignal((n) => n + 1);
  }, []);

  const focusSearch = useCallback(() => setFocusSignal((n) => n + 1), []);

  // The concept editor reports its live match count (as the writer types / after
  // a replace). The galley mounts that editor itself, so it wires this directly
  // rather than through the imperative handle the manuscript uses. Same gate as
  // reportManuscriptCount: only reflect it while search is open on the concept.
  const reportConceptCount = useCallback(
    (c: SearchCount) => {
      if (searchOpen && activeDoc === 'concept') setCount(query.length === 0 ? null : c);
    },
    [searchOpen, activeDoc, query],
  );

  // X2: a FIRST concept visit with the galley search already open mounts the
  // concept editor in the SAME commit the doc-switch effect re-applies the query
  // — but the TipTap view + search plugin don't exist yet, so that apply bails to
  // EMPTY and nothing ever re-applies (K3's observer skips 'concept'; the count
  // emitter gates on a null activeQuery). Re-apply the open query once the concept
  // has LOADED (plugin registered, matches computable), so counts/highlights
  // appear without a retype.
  const reapplyConceptQuery = useCallback(() => {
    if (searchOpen && activeDoc === 'concept' && query.length > 0) {
      applyQuery(query, caseSensitive, wholeWord);
    }
  }, [searchOpen, activeDoc, query, caseSensitive, wholeWord, applyQuery]);

  // The concept editor's load resolved: re-apply any open search query (X2) AND
  // bubble the readiness signal up (WorkspacePage gates Concept-scope restore on
  // it — GW3.3 §6). Composed so the one `onLoaded` slot serves both.
  const onConceptEditorLoaded = useCallback(() => {
    reapplyConceptQuery();
    onConceptLoaded?.();
  }, [reapplyConceptQuery, onConceptLoaded]);

  // Switching docs while search is open: clear the previous doc's highlights and
  // re-run the query against the new doc so the bar keeps working across a flip.
  const prevDocRef = useRef(activeDoc);
  useEffect(() => {
    if (prevDocRef.current !== activeDoc) {
      prevDocRef.current = activeDoc;
      // L: only touch the engines when a search is actually open — a doc switch
      // with the bar CLOSED must not dispatch real (no-op) clear transactions.
      if (searchOpen) {
        // resolveController now points at the NEW doc, so clear each possible
        // engine defensively.
        domFind.clear();
        getManuscriptSearch()?.clear();
        conceptEditorRef.current?.search.clear();
        if (query.length > 0) applyQuery(query, caseSensitive, wholeWord);
        else setCount(null);
      }
    }
  }, [activeDoc, searchOpen, query, caseSensitive, wholeWord, applyQuery, domFind, getManuscriptSearch, conceptEditorRef]);

  // K3: the three read-only docs (letter/continuity/canon) fetch their content
  // asynchronously. If the search bar is open when the content lands, the query
  // was applied over an empty/loading panel (0 matches) and would never update.
  // While searching a read-only doc, watch the active panel and re-apply in the
  // BACKGROUND (keep the index, no scroll) when its content changes — mirroring
  // the discipline the letter's review-deps re-render already provides.
  useEffect(() => {
    if (!searchOpen || query.length === 0) return;
    if (activeDoc === 'manuscript' || activeDoc === 'concept') return;
    const panel = readonlyPanels.current[activeDoc];
    if (!panel || typeof MutationObserver === 'undefined') return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const obs = new MutationObserver(() => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        domFindContainer.current = panel;
        const c = domFind.setQuery(
          query,
          { caseSensitive, wholeWord },
          { preserveIndex: true, skipScroll: true },
        );
        setCount(c);
      }, 150);
    });
    // childList/characterData only (NOT attributes) — the fallback highlight is a
    // className flip, and observing attributes would loop the re-apply forever.
    obs.observe(panel, { childList: true, subtree: true, characterData: true });
    return () => {
      obs.disconnect();
      if (timer) clearTimeout(timer);
    };
  }, [searchOpen, activeDoc, query, caseSensitive, wholeWord, domFind]);

  // A citation jump flips through `switchTo` (not a bare setActiveDoc) so the
  // target is marked visited + the editor flushes on leaving the manuscript.
  useImperativeHandle(
    ref,
    () => ({
      switchTo,
      openSearch,
      focusSearch,
      isSearchOpen: () => searchOpen,
      reportManuscriptCount: (c: SearchCount) => {
        if (searchOpen && activeDoc === 'manuscript') setCount(query.length === 0 ? null : c);
      },
    }),
    [switchTo, openSearch, focusSearch, searchOpen, activeDoc, query],
  );

  // Full ARIA tabs keyboard contract with AUTOMATIC activation (selection
  // follows focus — the simpler conformant pattern): Left/Up ← Right/Down →
  // wrap around, Home/End jump to the ends. Roving tabindex means only the
  // active tab is in the tab order; the arrows move between the rest.
  const onTabsKeyDown = useCallback(
    (e: KeyboardEvent<HTMLDivElement>) => {
      const tabCount = TAB_ORDER.length;
      const current = TAB_ORDER.indexOf(activeDoc);
      let next = -1;
      switch (e.key) {
        case 'ArrowRight':
        case 'ArrowDown':
          next = (current + 1) % tabCount;
          break;
        case 'ArrowLeft':
        case 'ArrowUp':
          next = (current - 1 + tabCount) % tabCount;
          break;
        case 'Home':
          next = 0;
          break;
        case 'End':
          next = tabCount - 1;
          break;
        default:
          return;
      }
      e.preventDefault();
      switchTo(TAB_ORDER[next]);
      tabRefs.current[next]?.focus();
    },
    [activeDoc, switchTo],
  );

  return (
    <>
      <div
        className="bp-galley-tabs"
        role="tablist"
        aria-label="Galley documents"
        data-testid="bp-galley-tabs"
        onKeyDown={onTabsKeyDown}
      >
        {TAB_ORDER.map((doc, i) => (
          <button
            key={doc}
            type="button"
            role="tab"
            id={tabDomId(doc)}
            aria-selected={activeDoc === doc}
            aria-controls={panelDomId(doc)}
            tabIndex={activeDoc === doc ? 0 : -1}
            className={`bp-galley-tab${activeDoc === doc ? ' bp-on' : ''}`}
            data-testid={`bp-galley-tab-${doc}`}
            onClick={() => switchTo(doc)}
            ref={(el) => {
              tabRefs.current[i] = el;
            }}
          >
            {DOC_LABELS[doc]}
          </button>
        ))}
      </div>

      {searchOpen && (
        <div className="bp-search-mount bp-search-mount-galley">
          <SearchBar
            query={query}
            onQueryChange={onQueryChange}
            caseSensitive={caseSensitive}
            onToggleCase={onToggleCase}
            wholeWord={wholeWord}
            onToggleWholeWord={onToggleWholeWord}
            count={count}
            onNext={onNext}
            onPrev={onPrev}
            onClose={closeSearch}
            writable={WRITABLE_DOCS.has(activeDoc)}
            onReplaceCurrent={onReplaceCurrent}
            onReplaceAll={onReplaceAll}
            scopeLabel={SEARCH_SCOPE[activeDoc]}
            focusSignal={focusSignal}
            tone="paper"
          />
          {replaceNotice && (
            <p className="bp-search-notice" role="status" data-testid="bp-search-notice">
              {replaceNotice}
            </p>
          )}
        </div>
      )}

      <div className="bp-ms-scroll">
        {/* Manuscript: ALWAYS mounted, hidden (not unmounted) when inactive so
            the editor's live state survives every switch. */}
        <div
          className="bp-galley-doc"
          role="tabpanel"
          id={panelDomId('manuscript')}
          aria-labelledby={tabDomId('manuscript')}
          data-testid="bp-galley-doc-manuscript"
          hidden={activeDoc !== 'manuscript'}
        >
          {children}
        </div>

        {/* Outline: a BlockNote free-form outliner (GW 3.8) with inline autosave,
            find-only search (not writable), lazy-mounted-then-persistent. */}
        {shows('outline') && (
          <div
            className="bp-galley-doc"
            role="tabpanel"
            id={panelDomId('outline')}
            aria-labelledby={tabDomId('outline')}
            data-testid="bp-galley-doc-outline"
            hidden={activeDoc !== 'outline'}
            ref={(el) => {
              readonlyPanels.current.outline = el;
            }}
          >
            <OutlineEditor projectId={projectId} />
          </div>
        )}

        {/* Concept + the read-only docs: mounted once visited, then only toggled
            hidden — no refetch-per-switch, no scroll loss. The concept is now a
            writable DocEditor (like the manuscript) whose own load-effect `active`
            guard prevents cross-project bleed; the three read-only docs carry
            useGalleyDoc's per-request project guard (Group A). */}
        {shows('concept') && (
          <div
            className="bp-galley-doc"
            role="tabpanel"
            id={panelDomId('concept')}
            aria-labelledby={tabDomId('concept')}
            data-testid="bp-galley-doc-concept"
            hidden={activeDoc !== 'concept'}
          >
            <ConceptDocEditor
              ref={conceptEditorRef}
              projectId={projectId}
              onSearchCountChange={reportConceptCount}
              onLoaded={onConceptEditorLoaded}
            />
          </div>
        )}
        {shows('letter') && (
          <div
            className="bp-galley-doc"
            role="tabpanel"
            id={panelDomId('letter')}
            aria-labelledby={tabDomId('letter')}
            data-testid="bp-galley-doc-letter"
            hidden={activeDoc !== 'letter'}
            ref={(el) => {
              readonlyPanels.current.letter = el;
            }}
          >
            <LetterDoc
              review={review}
              loading={reviewLoading}
              error={reviewError}
              onRetry={reviewRetry}
            />
          </div>
        )}
        {/* Continuity self-fetches: its reports live on story.expand JOB results
            (never on reviews — verified against the backend), so it reads
            listJobs rather than the review above. */}
        {shows('continuity') && (
          <div
            className="bp-galley-doc"
            role="tabpanel"
            id={panelDomId('continuity')}
            aria-labelledby={tabDomId('continuity')}
            data-testid="bp-galley-doc-continuity"
            hidden={activeDoc !== 'continuity'}
            ref={(el) => {
              readonlyPanels.current.continuity = el;
            }}
          >
            <ContinuityDoc projectId={projectId} />
          </div>
        )}
        {shows('canon') && (
          <div
            className="bp-galley-doc"
            role="tabpanel"
            id={panelDomId('canon')}
            aria-labelledby={tabDomId('canon')}
            data-testid="bp-galley-doc-canon"
            hidden={activeDoc !== 'canon'}
            ref={(el) => {
              readonlyPanels.current.canon = el;
            }}
          >
            <CanonBookDoc projectId={projectId} onCrosscheck={onCrosscheck} />
          </div>
        )}
      </div>
    </>
  );
});

GalleyPane.displayName = 'GalleyPane';
