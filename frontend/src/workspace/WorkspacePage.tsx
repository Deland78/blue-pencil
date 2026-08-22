/**
 * WorkspacePage (GW3 Phase 1, Task 4) — the two-pane "Desk" shell.
 *
 * A typesetter's desk at night: on the LEFT the Galley (the manuscript, the
 * writer's pen), on the RIGHT the Table (a placeholder region this task; Task 7
 * fills it with the composer). History docks behind a top-bar toggle.
 *
 * The GW 2.0 rail stack (Review / Canon / Story / Jazz / Voice) is retired —
 * those surfaces return through the Table composer across Phases 2–4 (an
 * accepted capability gap until then). What survives here: the manuscript
 * editor (with its severity anchors still painting — a DM4 CVD surface), the
 * reference-counted pen freeze that History drives, the job tray, and the
 * quiet meta-error note.
 */
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';
import { Link, useParams } from 'react-router-dom';
import { APP_VERSION } from '../version';
import {
  getProjectMeta,
  renameProject,
  listReviews,
  getReview,
  extractCanonFromText,
  crosscheckCanonFact,
  errText,
  ManuscriptApiError,
  type ProjectMeta,
  type ReviewDetail,
  type Issue,
  type TableAddressed,
  type TableTurnRequest,
  type DocKind,
  type Block,
} from './api';
import { applyAcceptedProposal } from './proposalApply';
import { selectNewestReview } from './selectNewestReview';
import { formLabel, fmtWords } from './projectFormat';
import { JobTray } from './JobTray';
import { ErrorBoundary } from './ErrorBoundary';
import { EditableTitle } from './EditableTitle';
import { ManuscriptEditor, type ManuscriptEditorHandle } from './ManuscriptEditor';
import type { ConceptDocEditorHandle } from './ConceptDocEditor';
import { HistoryRail } from './HistoryRail';
import { GalleyPane, type GalleyDoc, type GalleyPaneHandle } from './galley/GalleyPane';
import { DOC_LABELS } from './galley/docLabels';
import { runGotoCite } from './galley/gotoCite';
import { useTextSelection, type TextSelection } from './table/useTextSelection';
import { SelectionToolbar } from './table/SelectionToolbar';
import { TablePane, type TablePaneHandle } from './table/TablePane';
import { CostMeter } from './table/CostMeter';
import type { ComposerHandle } from './table/Composer';
import { CURRENT_PHASE } from './table/verbs';
import type { SearchCount } from './search/searchPlugin';
import {
  addQuote,
  capQuoteText,
  removeSentQuotes,
  sameQuote,
  type Quote,
} from './table/quotes';
import './theme.css';

/**
 * A tiny external store for the live word count. The count changes on every
 * keystroke; routing it through React state on WorkspaceBody would re-render the
 * whole page each time. Instead the editor pushes into this store and ONLY the
 * `<WordCount>` leaf re-subscribes — keystrokes repaint the meter, nothing else.
 */
interface WordCountStore {
  set: (n: number) => void;
  get: () => number | null;
  subscribe: (listener: () => void) => () => void;
}

function createWordCountStore(): WordCountStore {
  let count: number | null = null;
  const listeners = new Set<() => void>();
  return {
    set(n) {
      if (n === count) return;
      count = n;
      listeners.forEach((l) => l());
    },
    get: () => count,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/**
 * The quiet-notice copy for a citation MISS — the cited fragment isn't in the
 * doc the galley flipped to (a block cut from the current draft, or a stale
 * letter-pid from an older review). Named per doc so the writer knows WHERE.
 */
function citeMissCopy(doc: string): string {
  if (doc === 'manuscript') return "That passage isn't in the current draft.";
  if (doc === 'letter') return "That passage isn't in the current letter.";
  return "That passage isn't in the current document.";
}

/** The first ~n whitespace-delimited words of a section — names WHICH block a
 *  commit-section ack refers to (X4c: a multi-block drag commits only the anchor
 *  block, so the notice must say which one). */
function firstWords(text: string, n: number): string {
  return text.trim().split(/\s+/).slice(0, n).join(' ');
}

/** The top-bar live meter — the only thing that re-renders on a keystroke. */
function WordCount({ store }: { store: WordCountStore }) {
  const count = useSyncExternalStore(store.subscribe, store.get);
  if (count === null) return null;
  return (
    <span className="bp-wordcount" data-testid="bp-wordcount" aria-live="polite">
      {fmtWords(count)}
    </span>
  );
}

export function WorkspacePage() {
  const { id = '' } = useParams<{ id: string }>();
  // Keyed by project: EVERY per-project piece of state lives in WorkspaceBody,
  // so a manuscript switch resets it by REMOUNT (React unmounts the old body,
  // mounts a fresh one). This is what makes cross-project bleed structurally
  // impossible here — there is no surviving state to leak, and no hand-rolled
  // "adjust-state-during-render" reset block to keep in sync with the field set.
  return <WorkspaceBody key={id} projectId={id} />;
}

function WorkspaceBody({ projectId: id }: { projectId: string }) {
  const [project, setProject] = useState<ProjectMeta | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);
  // The editor owns load/autosave; History drives it through this imperative
  // handle (flush before POST, apply blocks with autosave suppressed, freeze
  // for the restore round-trip).
  const editorRef = useRef<ManuscriptEditorHandle>(null);
  // The concept editor's imperative handle (GW3.3). WorkspacePage owns it so the
  // "Commit section to canon" verb can read a whole concept block via
  // getBlockText(pid) at click-time, and GalleyPane attaches it to the mounted
  // ConceptDocEditor + drives its search / symmetric flush through it. Null until
  // the concept tab has been visited (the editor lazy-mounts). The History dock's
  // Concept-scope restore (GW3.3 §6) drives applyBlocks/flush through this handle.
  const conceptEditorRef = useRef<ConceptDocEditorHandle>(null);

  // ---- reference-counted pen freeze (preserved verbatim) -------------------
  // The editor exposes ONE shared setEditable(bool). Today only History drives
  // a flush → applyBlocks round-trip, but the freeze stays REFERENCE COUNTED so
  // the contract survives when Phase 2–4 surfaces (the Table composer's accept
  // round-trips) drive the same pen concurrently: the editor is editable only
  // when NO operation holds a freeze; the pen unfreezes exactly when the LAST
  // concurrent operation releases. A raw setEditable(true) in one caller's
  // `finally` would re-enable the pen while another is still mid-flush —
  // reopening the keystroke-loss window.
  const freezeCountRef = useRef(0);
  const acquireEditorFreeze = useCallback(() => {
    freezeCountRef.current += 1;
    // Only the 0 → 1 boundary flips the pens read-only. Freeze BOTH editors
    // (GW3.3): a scoped restore targets ONE doc, but the other must not stay
    // editable and race the round-trip. Null-safe — an unmounted concept editor
    // is skipped (a concept-scope restore can only start once it's mounted+loaded).
    if (freezeCountRef.current === 1) {
      editorRef.current?.setEditable(false);
      conceptEditorRef.current?.setEditable(false);
    }
  }, []);
  const releaseEditorFreeze = useCallback(() => {
    // Floor at 0 — a stray release must never drive the count negative (which
    // would let a later acquire fail to actually freeze).
    if (freezeCountRef.current === 0) return;
    freezeCountRef.current -= 1;
    // Only the 1 → 0 boundary hands both pens back.
    if (freezeCountRef.current === 0) {
      editorRef.current?.setEditable(true);
      conceptEditorRef.current?.setEditable(true);
    }
  }, []);

  // Which galley document is showing. CONTROLLED here (not inside GalleyPane) so
  // History-restore can force the manuscript to the front BEFORE applying blocks.
  const [activeDoc, setActiveDoc] = useState<GalleyDoc>('manuscript');
  // GW3.5: a live mirror of activeDoc so the table composer can read the active
  // galley doc AT SEND-TIME (not a stale closure) — see getActiveDoc on TablePane.
  const activeDocRef = useRef(activeDoc);
  activeDocRef.current = activeDoc;
  // Concept-first entry (GW3 P6 A2): a brand-new (empty) manuscript opens on the
  // Concept doc once its load resolves. But ANY manual tab switch during that
  // load must win — this latches true on the first user-driven switch so the
  // post-load flip never overrides a deliberate choice.
  const userSwitchedRef = useRef(false);
  // A citation jump routes its tab flip through GalleyPane's own switchTo (so the
  // doc is marked visited / the editor flushes) — reached via this handle.
  const galleyRef = useRef<GalleyPaneHandle>(null);
  // A definitive citation MISS (the target never appeared) surfaces a quiet
  // inline notice near the galley — never a silent no-op. Dismissible + auto-clears.
  const [citeMiss, setCiteMiss] = useState<string | null>(null);
  // The galley extraction acknowledgement (GW3 P6 #1 "Pull facts" + GW3.3 §5.6
  // "Commit section to canon"): an honest in-flight/queued note or an honest
  // error near the galley — never a silent no-op. `label` names WHICH verb fired
  // ('Pull facts' | 'Commit section') so the glyph row reads honestly; info
  // auto-clears, an error stays until dismissed.
  const [pullNotice, setPullNotice] = useState<{
    tone: 'info' | 'error';
    label: string;
    text: string;
  } | null>(null);
  // Monotonic extraction id shared by pull-facts + commit-section (they share the
  // one notice): a slower, older request's late response (success OR error) is
  // ignored so it can't clobber the notice for a newer one (last-started wins).
  const pullSeqRef = useRef(0);

  // Stable editor-driving callbacks (memoized so a keystroke-driven re-render
  // can't hand GalleyPane / HistoryRail / TablePane fresh function identities).
  const flushEditor = useCallback(
    () => editorRef.current?.flush() ?? Promise.resolve(true),
    [],
  );
  // A getter (not a render-time ref read) for the manuscript's last block id —
  // the selection toolbar calls it to gate "Continue from here" (J).
  const getLastBlockId = useCallback(
    (): string | null => editorRef.current?.lastBlockId() ?? null,
    [],
  );
  // GW3 P4: the galley SearchBar drives the manuscript's find-&-replace through
  // this getter (the editor mounts after the galley — null until ready).
  const getManuscriptSearch = useCallback(
    () => editorRef.current?.search ?? null,
    [],
  );
  // Scope-aware restore apply (GW3.3 §6). A restore can fire while a read-only
  // tab is active, and TipTap's position APIs throw against a display:none
  // subtree — so commit the tab flip to the DOM SYNCHRONOUSLY, THEN apply the
  // blocks on the live, on-screen SCOPED editor. Direct setActiveDoc (not
  // switchTo): a restore is not a manual switch and must not latch
  // userSwitchedRef; GalleyPane's parent-forced effect marks the doc visited.
  const applyRestoredBlocksScoped = useCallback(
    (doc: DocKind, blocks: Block[], updatedAt?: string) => {
      flushSync(() => setActiveDoc(doc));
      const handle = doc === 'concept' ? conceptEditorRef.current : editorRef.current;
      handle?.applyBlocks(blocks, updatedAt);
    },
    [],
  );
  // The proposal-apply flow (Table Accept) is manuscript-only and must NEVER flip
  // to the concept — it keeps a manuscript-bound wrapper.
  const applyRestoredBlocks = useCallback(
    (blocks: Block[], updatedAt?: string) => applyRestoredBlocksScoped('manuscript', blocks, updatedAt),
    [applyRestoredBlocksScoped],
  );

  // ---- concept-first entry (GW3 P6 A2) ------------------------------------
  // A manual galley tab switch (click, keyboard nav, or a programmatic
  // citation/switchTo — all funnel through onActiveDocChange) latches the
  // "user chose" flag so the post-load empty-manuscript flip can't override it.
  // (A restore goes through setActiveDoc directly, NOT here, so it never counts
  // as a manual switch.)
  const onGalleyTabChange = useCallback((d: GalleyDoc) => {
    userSwitchedRef.current = true;
    setActiveDoc(d);
  }, []);
  // The editor reports emptiness once its load resolves. A brand-new (empty)
  // manuscript opens on the Concept doc so the writer starts there — but only
  // when the writer hasn't already switched tabs during the load.
  const onManuscriptLoaded = useCallback((isEmpty: boolean) => {
    if (isEmpty && !userSwitchedRef.current) setActiveDoc('concept');
  }, []);

  // ---- Phase 3: an accepted slip applied → refresh the galley -------------
  // After a proposal/append Accept lands on the server, the manuscript moved;
  // re-fetch it, flip the galley to the manuscript, apply the fresh blocks (this
  // re-emits the word count), and scroll+flash the block that changed/landed.
  // Runs the SAME never-rewrite dance as HistoryRail's restore (review A): FREEZE
  // the pen, FLUSH pending autosave FIRST (so an un-debounced edit is versioned
  // and the re-fetch includes it — applyBlocks can't clobber a keystroke), then
  // apply via `applyRestoredBlocks` (flushSync-then-applyBlocks so TipTap's
  // position APIs never run against a display:none subtree), release on every path.
  const onProposalApplied = useCallback(
    (blockId?: string) => {
      void applyAcceptedProposal(
        {
          projectId: id,
          flushEditor,
          acquireEditorFreeze,
          releaseEditorFreeze,
          applyRestoredBlocks,
          scrollToBlock: (bid) => editorRef.current?.scrollToBlock(bid),
        },
        blockId,
      );
    },
    [id, flushEditor, acquireEditorFreeze, releaseEditorFreeze, applyRestoredBlocks],
  );

  // ---- citation chips → jump the galley -----------------------------------
  // A citation chip in the transcript flips the galley to the cited doc, then
  // scrolls + flashes the fragment. The flip is CONTROLLED here (activeDoc), so
  // gotoCite drives setActiveDoc through flushSync BEFORE scrolling — the same
  // display:none-avoiding order the History restore path uses.
  const gotoCite = useCallback((doc: string, refId: string) => {
    void runGotoCite(doc, refId, {
      // Route the flip through GalleyPane's switchTo (marks visited / flushes the
      // editor) — runGotoCite wraps this in flushSync so the flip lands before scroll.
      setActiveDoc: (d) => galleyRef.current?.switchTo(d),
      // scrollToBlock returns whether the block exists — gotoCite polls it and,
      // on a definitive miss (stale/cut block), calls onMiss below.
      scrollManuscriptBlock: (blockId) => editorRef.current?.scrollToBlock(blockId) ?? false,
      onMiss: (missedDoc) => setCiteMiss(citeMissCopy(missedDoc)),
    });
  }, []);

  // A citation miss auto-clears after a few seconds (still dismissible) so the
  // quiet notice never lingers as clutter.
  useEffect(() => {
    if (!citeMiss) return;
    const t = window.setTimeout(() => setCiteMiss(null), 6000);
    return () => window.clearTimeout(t);
  }, [citeMiss]);

  // The manuscript reports its live match count (as the writer types / after a
  // replace) — forward it to the galley, which alone knows if its search is open.
  const onManuscriptSearchCount = useCallback((c: SearchCount) => {
    galleyRef.current?.reportManuscriptCount(c);
  }, []);

  // ---- Ctrl/Cmd+F scoping (Binding 8, Task 14) -----------------------------
  // Capture-phase so we beat the browser's native find. The pane that owns focus
  // wins: focus inside the table (composer/thread) → the table's find bar; any
  // other focus (manuscript, a galley doc, nothing) → the galley bar (default).
  // A second Ctrl+F on an already-open bar re-focuses its input instead of
  // reopening. (Esc closes from within the bar, which holds focus after opening.)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const isFind =
        (e.key === 'f' || e.key === 'F') && (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey;
      if (!isFind) return;
      const active = document.activeElement;
      const inTable = active instanceof Element && active.closest('[data-testid="bp-table"]') !== null;
      // The pane that owns focus handles it. If the TABLE handle is missing (its
      // pane crashed into the ErrorBoundary — the crash residual behind J5), fall
      // back to the galley, which is always mounted. If NEITHER handle exists,
      // don't preventDefault — let the browser's native find run rather than
      // swallow Ctrl+F into a dead end (never throws either way — J5).
      const handle = (inTable ? tablePaneRef.current : galleyRef.current) ?? galleyRef.current;
      if (!handle) return;
      e.preventDefault();
      if (handle.isSearchOpen()) handle.focusSearch();
      else handle.openSearch();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, []);

  // ---- the composer pre-fill handle (verbs + suggestion chips) -------------
  // Owned here so the LEFT selection toolbar (verbs) and the RIGHT composer
  // share one imperative target. A phase-2 ask-the-room verb substitutes its
  // quote and drives `prefill(text, addressed)` (wired below, once the selection
  // hook's `clearSelection` is in scope).
  const composerRef = useRef<ComposerHandle>(null);
  // The imperative handle to the RIGHT table pane — the LEFT selection toolbar's
  // Phase-3 structured verbs (Show me the fix / Continue from here / Tighten@3)
  // post straight through it (the post + stream wiring lives in TablePane).
  const tablePaneRef = useRef<TablePaneHandle>(null);

  // ---- session cost meter --------------------------------------------------
  // Event-driven, never polled: the meter fetches on mount and each time
  // TablePane reports a SETTLED turn (completed OR failed — a failed leg still
  // bills), by bumping the refresh signal.
  const [costRefresh, setCostRefresh] = useState(0);
  const onTurnSettled = useCallback(() => setCostRefresh((n) => n + 1), []);

  // ---- review anchors (the manuscript still paints severity marks) ---------
  // Review state lives here only to feed the editor's issue anchors — the DM4
  // CVD surface (Must=solid · Should=dashed · Could=dotted · strength=double).
  // The ReviewRail that used to render these issues is gone; the anchors stay.
  const [review, setReview] = useState<ReviewDetail | null>(null);
  // The Letter/Continuity galley docs read this same review, so its fetch state
  // (loading / honest error) rides alongside it rather than being re-fetched.
  const [reviewLoading, setReviewLoading] = useState(true);
  const [reviewError, setReviewError] = useState<string | null>(null);
  // A clicked anchor sets its issue active — an honest, VISIBLE response (the
  // galley footer names the selected note) rather than a silent no-op now that
  // there is no rail to focus.
  const [activeIssueId, setActiveIssueId] = useState<string | null>(null);
  // Live word count, derived client-side from the manuscript blocks (no
  // endpoint exists or is needed). It lives in an external store — NOT React
  // state — so a keystroke repaints only the <WordCount> meter, never the whole
  // page. Stable for this body's lifetime (a project switch remounts anyway);
  // a lazy useState initializer keeps ONE instance without a ref-during-render.
  const [wordCountStore] = useState(createWordCountStore);
  // History dock (open/closed) — a real top-bar toggle with visible state.
  const [historyOpen, setHistoryOpen] = useState(false);
  // History dock scope (GW3.3 §6): which versioned doc the rail lists/diffs/
  // restores. Initialized from the galley's active doc when the dock opens.
  const [historyScope, setHistoryScope] = useState<DocKind>('manuscript');
  // A restore round-trip is in flight — locks the scope tabs so a mid-restore
  // flip can't re-key (unmount) the rail (HistoryRail drives this via onBusyChange).
  const [historyBusy, setHistoryBusy] = useState(false);
  // Scope change: the galley FOLLOWS (switchTo mounts the concept editor and
  // shows the doc the writer is about to restore). Locked while a restore runs.
  const onHistoryScopeChange = useCallback(
    (scope: DocKind) => {
      if (historyBusy) return;
      setHistoryScope(scope);
      galleyRef.current?.switchTo(scope);
    },
    [historyBusy],
  );
  // Concept-editor readiness (GW3.3 §6): the concept editor lazy-mounts and loads
  // asynchronously; a Concept-scope restore must wait for its load to resolve (the
  // doc is in the editor + the search plugin is registered) before applyBlocks can
  // land safely. Fed by GalleyPane's onConceptLoaded; a load ERROR never fires it,
  // so Restore stays honestly disabled and the editor's own error+retry shows in
  // the galley the scope switch flipped forward. (Resets by remount on project
  // switch — the keyed-body contract.)
  const [conceptReady, setConceptReady] = useState(false);
  const onConceptLoaded = useCallback(() => setConceptReady(true), []);
  // History restore applies to the CURRENT scope's editor (the manuscript path
  // stays via applyRestoredBlocks above, which onProposalApplied uses).
  const applyRestoredForHistory = useCallback(
    (blocks: Block[], updatedAt?: string) => applyRestoredBlocksScoped(historyScope, blocks, updatedAt),
    [applyRestoredBlocksScoped, historyScope],
  );
  // Flush the scoped editor before the restore POST (never-rewrite leg 1). A
  // missing concept handle aborts the restore (belt-and-braces; the readiness gate
  // makes it unreachable). The manuscript handle defaults TRUE — nothing to flush
  // into the server means the restore may proceed.
  const flushHistoryEditor = useCallback(() => {
    if (historyScope === 'concept') {
      return conceptEditorRef.current?.flush() ?? Promise.resolve(false);
    }
    return editorRef.current?.flush() ?? Promise.resolve(true);
  }, [historyScope]);
  // Bump to re-run the review load (the Letter doc's error-state Retry).
  const [reviewReloadKey, setReviewReloadKey] = useState(0);
  const retryReview = useCallback(() => setReviewReloadKey((k) => k + 1), []);

  // ---- the table: quotes on the desk -------------------------------------
  // The fragments the writer has brought over from the galley. Owned here so
  // the selection toolbar (left) and the composer (right) share one list; the
  // TablePane rehydrates its own transcript. `addQuote` enforces dedup + the
  // MAX_QUOTES cap. Reset on project switch below (never carry A's quotes to B).
  const [quotes, setQuotes] = useState<Quote[]>([]);
  // A flash pulse target for the tray: when the writer re-brings a fragment
  // already on the table, we pulse the existing chip instead of adding a
  // duplicate. `nonce` bumps so re-bringing the SAME chip re-fires the pulse.
  const [flash, setFlash] = useState<{ index: number; nonce: number } | null>(null);
  // Native text selection over the galley, resolved to a source-aware fragment.
  const { selection, clear: clearSelection } = useTextSelection();

  const bringToTable = useCallback(
    (sel: TextSelection) => {
      // Cap the text up front so the duplicate check compares the SAME value the
      // tray will store (a >2000-char passage is truncated identically).
      const candidate: Quote = {
        doc: sel.doc,
        blockId: sel.blockId,
        pid: sel.pid,
        text: capQuoteText(sel.text),
      };
      const dupIndex = quotes.findIndex((q) => sameQuote(q, candidate));
      if (dupIndex >= 0) {
        // Already on the table — flash the existing chip rather than duplicate it.
        setFlash((f) => ({ index: dupIndex, nonce: (f?.nonce ?? 0) + 1 }));
      } else {
        // addQuote still enforces the hard cap (silent) as a backstop to the
        // toolbar's disabled-at-cap primary verb.
        setQuotes((prev) => addQuote(prev, candidate));
      }
      // Drop the native highlight so the toolbar hides and the chip stands alone.
      clearSelection();
    },
    [quotes, clearSelection],
  );

  const removeQuote = useCallback((index: number) => {
    setQuotes((prev) => prev.filter((_, i) => i !== index));
  }, []);

  // A phase-2 ask-the-room verb pre-fills the composer with a quoted question
  // and dismisses the toolbar (clearSelection hides the floating popover).
  const prefillComposer = useCallback(
    (_selection: TextSelection, opts: { addressed: TableAddressed; template: string }) => {
      composerRef.current?.prefill(opts.template, opts.addressed);
      clearSelection();
    },
    [clearSelection],
  );

  // A phase-3 structured verb posts a typed draft request straight to the Writer:
  // the selection becomes the turn's manuscript quote (capped identically to the
  // tray path) and `mode` names the draft leg. The post + stream wiring lives in
  // TablePane (reached via its imperative handle); dismiss the toolbar after.
  const postStructured = useCallback(
    (selection: TextSelection, opts: { mode: TableTurnRequest['mode']; text: string }) => {
      const quote: Quote = {
        doc: selection.doc,
        blockId: selection.blockId,
        pid: selection.pid,
        text: capQuoteText(selection.text),
      };
      tablePaneRef.current?.postStructured(quote, { mode: opts.mode, text: opts.text });
      clearSelection();
    },
    [clearSelection],
  );

  // Pull facts (GW3 P6 #1): fire the A4 extraction job for the selection; the
  // proposed facts arrive at the desk as fact slips. Honest in-flight/queued
  // acknowledgement + honest error — never a silent no-op.
  const onPullFacts = useCallback(
    (selection: TextSelection) => {
      const source: 'concept' | 'manuscript' =
        selection.doc === 'concept' ? 'concept' : 'manuscript';
      const sourceRef = selection.blockId ?? selection.pid ?? '';
      const seq = (pullSeqRef.current += 1);
      setPullNotice({ tone: 'info', label: 'Pull facts', text: 'Pulling facts from your selection…' });
      void extractCanonFromText(id, { text: selection.text, source, sourceRef })
        .then(() => {
          if (seq !== pullSeqRef.current) return; // a newer pull supersedes this one
          setPullNotice({
            tone: 'info',
            label: 'Pull facts',
            text: 'Pulling facts — proposed facts will arrive at the desk to approve.',
          });
        })
        .catch((err) => {
          if (seq !== pullSeqRef.current) return; // stale failure — don't clobber
          setPullNotice({
            tone: 'error',
            label: 'Pull facts',
            text: `Couldn't pull facts: ${errText(err, 'please try again.')}`,
          });
        });
      clearSelection();
    },
    [id, clearSelection],
  );

  // Commit section to canon (GW3.3 §5.6): the concept-only successor to the
  // retired ConceptGalleyDoc per-block button. The selection only names WHICH
  // concept block — we read that block's WHOLE text via the concept editor's
  // getBlockText(pid) and queue the canon extraction over it (so the writer never
  // has to select the exact section boundaries). Honest states: a getBlockText
  // miss (no such block / blank) is a human error, no network call; the queued
  // ack and error share the pull notice (label "Commit section") + the same
  // last-started-wins guard. The per-block ✓ memory is NOT ported — the backend's
  // (source_ref, content_hash) claim makes an unchanged re-commit a no-bill no-op.
  const onCommitSection = useCallback(
    (selection: TextSelection) => {
      const pid = selection.pid ?? '';
      const text = conceptEditorRef.current?.getBlockText(pid) ?? null;
      if (!text || !text.trim()) {
        // X3: claim the shared notice under last-started-wins so an OLDER in-flight
        // pull-facts/commit resolution can't clobber this honest miss with an info
        // ack. The load-bearing "Couldn't…" phrasing is the TEXTUAL error signal
        // (colourblind-safe beside the ⚠ glyph + role=alert) — keep it verbatim.
        pullSeqRef.current += 1;
        setPullNotice({
          tone: 'error',
          label: 'Commit section',
          text: "Couldn't find that section — reselect and try again.",
        });
        clearSelection();
        return;
      }
      const seq = (pullSeqRef.current += 1);
      // X4a: an HONEST in-flight note during the round-trip — no promise yet.
      setPullNotice({ tone: 'info', label: 'Commit section', text: 'Committing this section…' });
      const snippet = firstWords(text, 8);
      void extractCanonFromText(id, { text, source: 'concept', sourceRef: pid })
        .then(() => {
          if (seq !== pullSeqRef.current) return; // a newer request supersedes this
          // X4b/c: a NON-promissory ack — "any new" is honest about the dedup case
          // (an unchanged re-commit queues but yields no new facts), and the named
          // snippet says WHICH block was committed (the multi-block-drag ambiguity).
          setPullNotice({
            tone: 'info',
            label: 'Commit section',
            text: `Committed “${snippet}…” — any new facts will appear at the desk.`,
          });
        })
        .catch((err) => {
          if (seq !== pullSeqRef.current) return; // stale failure — don't clobber
          // Load-bearing "Couldn't…" textual error signal (see the miss branch).
          setPullNotice({
            tone: 'error',
            label: 'Commit section',
            text: `Couldn't commit this section: ${errText(err, 'please try again.')}`,
          });
        });
      clearSelection();
    },
    [id, clearSelection],
  );

  // Crosscheck a canon fact (GW 3.4 PR 2): fire the continuity gate scoped to one
  // fact against the whole story. Mirrors onPullFacts — an honest in-flight note,
  // an honest error, sharing the pull notice + its last-started-wins guard. On
  // success we ALSO watch the returned job so the resulting `continuity` slip
  // lands at the desk promptly. Returns the promise so the Canon Book row can
  // hold its brief per-row busy state until the submit round-trips.
  const onCrosscheck = useCallback(
    (factId: string): Promise<void> => {
      const seq = (pullSeqRef.current += 1);
      setPullNotice({
        tone: 'info',
        label: 'Crosscheck',
        text: 'Crosschecking this fact against the story — the result will arrive at the desk.',
      });
      return crosscheckCanonFact(id, factId)
        .then(({ job_id }) => {
          // Watch the job UNCONDITIONALLY so its continuity slip lands promptly.
          // The shared `pullSeqRef` is bumped by pull/commit too, but a later
          // pull must NOT suppress THIS crosscheck's watch — only the notice is
          // last-action-wins. The crosscheck job is exclusive per project, so
          // watching it is always the right job.
          if (job_id) tablePaneRef.current?.watchEnrichment(job_id);
          if (seq !== pullSeqRef.current) return; // notice only: newest action wins
          setPullNotice({
            tone: 'info',
            label: 'Crosscheck',
            text: 'Crosschecking — the result will arrive at the desk.',
          });
        })
        .catch((err) => {
          if (seq !== pullSeqRef.current) return; // stale failure — don't clobber
          // A 409 means a crosscheck is already running: show ITS message plainly
          // and NEVER re-attach the watch to the other fact's job id (Fable pin
          // §4.3) — watchEnrichment is wired only on the success path above, so
          // that holds by construction.
          const already = err instanceof ManuscriptApiError && err.status === 409;
          setPullNotice({
            tone: 'error',
            label: 'Crosscheck',
            text: already ? errText(err) : `Couldn't crosscheck: ${errText(err, 'please try again.')}`,
          });
        });
    },
    [id],
  );

  // The in-flight/queued "pulling facts" note auto-clears after a few seconds so
  // it never lingers as clutter; an ERROR stays until the writer dismisses it.
  useEffect(() => {
    if (!pullNotice || pullNotice.tone !== 'info') return;
    const t = window.setTimeout(() => setPullNotice(null), 6000);
    return () => window.clearTimeout(t);
  }, [pullNotice]);

  // The composer posted a turn — clear ONLY the chips that rode on it, by value,
  // so a chip the writer added while the post was in flight is not lost. Memoized
  // so TablePane keeps a stable onSent identity across keystroke re-renders.
  const clearSentQuotes = useCallback(
    (sent: Quote[]) => setQuotes((prev) => removeSentQuotes(prev, sent)),
    [],
  );

  // When History docks open, dismiss any active selection toolbar — it sits
  // BELOW the dock + scrim (z 60 < 70/71), and a popover stranded under the scrim
  // would be a phantom control. Clearing the selection state hides it outright.
  useEffect(() => {
    if (historyOpen) clearSelection();
  }, [historyOpen, clearSelection]);

  // No hand-rolled project-switch reset: WorkspaceBody is keyed by project in
  // WorkspacePage, so a switch remounts this component and every piece of state
  // above starts fresh. (The old adjust-state-during-render block had to list
  // every field by hand and silently bled a field it forgot.)

  const issues: Issue[] = useMemo(
    () => (review ? [...review.anchored, ...review.general_notes] : []),
    [review],
  );
  const activeIssue = useMemo(
    () => issues.find((i) => i.id === activeIssueId) ?? null,
    [issues, activeIssueId],
  );

  // Load the newest review (if any) once per project. A running/never-reviewed
  // manuscript resolves to null → the manuscript simply carries no anchors.
  // Belt-and-braces cross-project guard: refuse a payload for another project.
  useEffect(() => {
    if (!id) return;
    let active = true;
    setReviewLoading(true);
    setReviewError(null);
    void (async () => {
      try {
        const list = await listReviews(id);
        if (!active) return;
        if (!list || list.length === 0) {
          // No review yet is not an error — the Letter/Continuity docs show
          // their honest empty state.
          setReview(null);
          return;
        }
        // Pick the newest review that actually FINISHED (status 'done'), NOT just
        // the newest by created_at: a concept read has version_number=null (Task 8
        // c1) so version sort is wrong, AND a TOCTOU-aborted duplicate or a failed
        // concept read is newest-by-time but carries no anchors — selecting it would
        // permanently shadow the last good letter and evict its margin anchors (F1).
        // Falls back to the newest overall when none are done (first-run empty/loading).
        const newest = selectNewestReview(list);
        if (!newest) {
          setReview(null);
          return;
        }
        const detail = await getReview(id, newest.id);
        if (active && detail.project_id === id) setReview(detail);
      } catch (err) {
        if (active) {
          setReview(null);
          setReviewError(
            err instanceof ManuscriptApiError ? err.detail ?? err.message : 'Could not load the review',
          );
        }
      } finally {
        if (active) setReviewLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [id, reviewReloadKey]);

  // The frame renders regardless of the result; meta only enriches the header.
  useEffect(() => {
    if (!id) return;
    let active = true;
    void (async () => {
      try {
        const meta = await getProjectMeta(id);
        if (active) { setProject(meta); setMetaError(null); }
      } catch (err) {
        // Surface a quiet, honest note without blocking the frame.
        if (active) setMetaError(err instanceof ManuscriptApiError ? err.detail ?? err.message : 'Could not load project');
      }
    })();
    return () => { active = false; };
  }, [id]);

  const title = project?.title ?? (metaError ? 'Project' : 'Loading…');
  const kicker = project ? `${formLabel(project.story_type)} · Draft` : 'Manuscript';

  // GW 3.8 PR2: rename the story from the header. Persist via the narrow PATCH,
  // then reflect the new title locally so the header + breadcrumb update without a
  // reload. Errors propagate to EditableTitle, which keeps the editor open.
  const onRenameStory = useCallback(async (next: string) => {
    if (!id) return;
    const updated = await renameProject(id, next);
    setProject((prev) => (prev ? { ...prev, title: updated.title } : prev));
  }, [id]);

  return (
    <div className="bp-root">
      <header className="bp-topbar">
        <Link to="/" className="bp-wordmark">
          Ghost&nbsp;Writer <span className="bp-tick">{APP_VERSION}</span>
        </Link>
        <span className="bp-crumb">
          <Link to="/" className="bp-toplink bp-toplink-nav">Library</Link>
          {' / '}
          <EditableTitle title={title} canEdit={!!project} onRename={onRenameStory} />
        </span>
        <span className="bp-spacer" />
        <WordCount store={wordCountStore} />
        <CostMeter projectId={id} refreshSignal={costRefresh} />
        <Link
          to="/studio"
          className="bp-toplink bp-toplink-nav"
          data-testid="bp-studio-link"
        >
          Config
        </Link>
        <button
          type="button"
          className={`bp-history-toggle${historyOpen ? ' bp-on' : ''}`}
          data-testid="bp-history-toggle"
          aria-pressed={historyOpen}
          onClick={() => {
            // Init the scope from the active doc on OPEN. The side effect lives
            // OUTSIDE the setState updater — the codebase bans setState-callback
            // side effects (StrictMode double-invokes them).
            if (!historyOpen) setHistoryScope(activeDoc === 'concept' ? 'concept' : 'manuscript');
            setHistoryOpen(!historyOpen);
          }}
        >
          History
        </button>
      </header>

      <div className="bp-stage">
        {/* LEFT — the Galley: the manuscript (Task 5 wraps it in a document
            switcher; structure it so the switcher can slot above the scroll). */}
        <section className="bp-galley" data-testid="bp-galley" aria-label="The galley">
          {/* The five-document galley: a tab switcher over one paper surface.
              The manuscript editor is passed as children so it stays MOUNTED
              (hidden, never unmounted) when another document is active — its
              autosave/anchors/token survive every switch. */}
          <GalleyPane
            ref={galleyRef}
            projectId={id}
            activeDoc={activeDoc}
            onActiveDocChange={onGalleyTabChange}
            review={review}
            reviewLoading={reviewLoading}
            reviewError={reviewError}
            reviewRetry={retryReview}
            flushEditor={flushEditor}
            getManuscriptSearch={getManuscriptSearch}
            conceptEditorRef={conceptEditorRef}
            onConceptLoaded={onConceptLoaded}
            onCrosscheck={onCrosscheck}
          >
            <article className="bp-paper">
              <header className="bp-ms-head">
                <div className="bp-kicker">{kicker}</div>
                <h1>{title}</h1>
                {project?.description && <div className="bp-byline">{project.description}</div>}
              </header>
              {metaError && (
                <p className="bp-detail bp-detail-warn">
                  (Couldn't load this project's details: {metaError})
                </p>
              )}
              <ErrorBoundary label="The manuscript">
                <ManuscriptEditor
                  ref={editorRef}
                  projectId={id}
                  issues={issues}
                  onAnchorClick={setActiveIssueId}
                  onWordCountChange={wordCountStore.set}
                  onSearchCountChange={onManuscriptSearchCount}
                  onLoaded={onManuscriptLoaded}
                />
              </ErrorBoundary>
            </article>
          </GalleyPane>
          {citeMiss && (
            // A quiet, dismissible miss notice: a citation whose target isn't in
            // the current draft/letter. Colourblind-safe — a glyph + text label,
            // not hue. role="status" so it's announced without stealing focus.
            <div className="bp-cite-miss" data-testid="bp-cite-miss" role="status">
              <span className="bp-cite-miss-mark" aria-hidden="true">⚑</span>
              <span className="bp-cite-miss-text">{citeMiss}</span>
              <button
                type="button"
                className="bp-cite-miss-close"
                data-testid="bp-cite-miss-close"
                aria-label="Dismiss"
                onClick={() => setCiteMiss(null)}
              >
                ×
              </button>
            </div>
          )}
          {pullNotice && (
            // Extraction acknowledgement (GW3 P6 #1 "Pull facts" + GW3.3 §5.6
            // "Commit section"). Colourblind-safe: the label NAMES THE VERB, and
            // the tone rides on the glyph (⚠ vs ⤴) + role (alert vs status) + the
            // load-bearing "Couldn't…" error copy — never hue.
            <div
              className={`bp-pull-notice bp-pull-notice-${pullNotice.tone}`}
              data-testid="bp-pull-notice"
              role={pullNotice.tone === 'error' ? 'alert' : 'status'}
            >
              <span className="bp-pull-notice-mark" aria-hidden="true">
                {pullNotice.tone === 'error' ? '⚠' : '⤴'}
              </span>
              <span className="bp-pull-notice-label">{pullNotice.label}</span>
              <span className="bp-pull-notice-text">{pullNotice.text}</span>
              <button
                type="button"
                className="bp-pull-notice-close"
                data-testid="bp-pull-notice-close"
                aria-label="Dismiss"
                onClick={() => setPullNotice(null)}
              >
                ×
              </button>
            </div>
          )}
          <footer className="bp-ms-foot">
            {activeIssue ? (
              // A clicked anchor's honest, visible response.
              <span className="bp-foot-note" data-testid="bp-active-note">
                <span className={`bp-foot-sev bp-foot-sev-${activeIssue.severity}`}>
                  {activeIssue.severity}
                </span>
                {activeIssue.summary}
                <button
                  type="button"
                  className="bp-foot-clear"
                  onClick={() => setActiveIssueId(null)}
                  aria-label="Clear the selected note"
                >
                  ×
                </button>
              </span>
            ) : (
              <span className="bp-legend">
                <span><i style={{ background: 'var(--bp-blue)' }} /> blue pencil = AI text</span>
                <span><i style={{ background: 'var(--bp-red)' }} /> must</span>
                <span><i style={{ background: 'var(--bp-amber)' }} /> should</span>
                <span><i style={{ background: 'var(--bp-paper-text-dim)' }} /> could</span>
                <span><i style={{ background: 'var(--bp-teal)' }} /> strength</span>
              </span>
            )}
          </footer>
        </section>

        {/* RIGHT — the Table: the live conversation surface. The writer brings a
            galley fragment over (the quote chips), addresses the room, and posts
            a turn; the transcript rehydrates across reloads. Editor/Writer voices
            arrive in later phases. */}
        <aside className="bp-table" data-testid="bp-table" aria-label="The table">
          <div className="bp-table-head">
            <h2>The table</h2>
          </div>
          <ErrorBoundary label="The table">
            <TablePane
              key={id}
              projectId={id}
              quotes={quotes}
              onRemoveQuote={removeQuote}
              onSent={clearSentQuotes}
              flashIndex={flash?.index ?? null}
              flashSignal={flash?.nonce ?? 0}
              onGotoCite={gotoCite}
              onTurnSettled={onTurnSettled}
              onProposalApplied={onProposalApplied}
              onLetterSettled={retryReview}
              getManuscriptEmpty={() => {
                // Live emptiness, read at click-time (not a mount snapshot): a
                // writer who typed a first paragraph after load must NOT get the
                // concept offer. `null` = unknown (pre-load) → TablePane treats it
                // as NOT-empty, so a manuscript read; `0` = truly empty.
                const c = wordCountStore.get();
                return c == null ? null : c === 0;
              }}
              getActiveDoc={() => activeDocRef.current}
              composerRef={composerRef}
              paneRef={tablePaneRef}
            />
          </ErrorBoundary>
        </aside>
      </div>

      {/* The floating red-pencil selection toolbar. Fixed-positioned, so it
          renders here but paints over the galley at the selection's rect. Its
          single Phase-1 verb ("Bring to the table") pulls the fragment onto the
          desk; nothing renders when there is no selection. */}
      <SelectionToolbar
        // Gate on History too (belt-and-braces with the clear-on-open effect):
        // never float the toolbar under the dock/scrim.
        selection={historyOpen ? null : selection}
        phase={CURRENT_PHASE}
        quotes={quotes}
        // Read the manuscript's final block id — gates "Continue from here" to a
        // selection at the very end of the draft. A getter (not a ref read during
        // render); the toolbar calls it while measuring a fresh selection.
        getLastBlockId={getLastBlockId}
        onBringToTable={bringToTable}
        onPrefillComposer={prefillComposer}
        onPostStructured={postStructured}
        onPullFacts={onPullFacts}
        onCommitSection={onCommitSection}
      />

      {/* History docked behind the top-bar toggle: a panel that slides in over
          the galley. A Manuscript · Concept scope switch (GW3.3 §6) sits under
          the head; the rail is re-keyed per {project, scope} so a scope flip
          remounts it against the other doc's version stream, and the flush /
          applyRestoredBlocks / freeze wiring is now scope-aware. Keyed by project
          so switching manuscripts resets its selection + list. */}
      {historyOpen && (
        <>
          <button
            type="button"
            className="bp-history-scrim"
            aria-label="Close history"
            onClick={() => setHistoryOpen(false)}
          />
          <div className="bp-history-dock" role="dialog" aria-label="Version history">
            <div className="bp-history-dock-head">
              <h2>History</h2>
              <button
                type="button"
                className="bp-history-dock-close"
                onClick={() => setHistoryOpen(false)}
              >
                Close
              </button>
            </div>
            {/* Scope switch — two tabs; Left/Right arrows toggle. Disabled while
                a restore is in flight so a mid-restore flip can't re-key the rail. */}
            <div
              className="bp-hist-scope"
              role="tablist"
              aria-label="History scope"
              onKeyDown={(e) => {
                if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
                e.preventDefault();
                onHistoryScopeChange(historyScope === 'manuscript' ? 'concept' : 'manuscript');
              }}
            >
              {(['manuscript', 'concept'] as const).map((d) => (
                <button
                  key={d}
                  type="button"
                  role="tab"
                  id={`bp-hist-scope-tab-${d}`}
                  aria-selected={historyScope === d}
                  aria-controls="bp-history-dock-body"
                  tabIndex={historyScope === d ? 0 : -1}
                  className={`bp-hist-scope-tab${historyScope === d ? ' bp-on' : ''}`}
                  data-testid={`bp-hist-scope-${d}`}
                  disabled={historyBusy}
                  title={historyBusy ? 'A restore is in progress' : undefined}
                  onClick={() => onHistoryScopeChange(d)}
                >
                  {DOC_LABELS[d]}
                </button>
              ))}
            </div>
            <div
              className="bp-history-dock-body"
              id="bp-history-dock-body"
              role="tabpanel"
              aria-labelledby={`bp-hist-scope-tab-${historyScope}`}
            >
              <ErrorBoundary label="Version history">
                <HistoryRail
                  key={`history-${id}-${historyScope}`}
                  projectId={id}
                  doc={historyScope}
                  flushEditor={flushHistoryEditor}
                  applyRestoredBlocks={applyRestoredForHistory}
                  acquireEditorFreeze={acquireEditorFreeze}
                  releaseEditorFreeze={releaseEditorFreeze}
                  restoreDisabledReason={
                    historyScope === 'concept' && !conceptReady ? 'The concept is still loading' : null
                  }
                  onBusyChange={setHistoryBusy}
                />
              </ErrorBoundary>
            </div>
          </div>
        </>
      )}

      {/* Keyed by project so /write/A → /write/B remounts the tray: fresh job
          list, no cross-project display, all old EventSources torn down. */}
      <ErrorBoundary label="The job tray">
        <JobTray key={id} projectId={id} />
      </ErrorBoundary>
    </div>
  );
}
