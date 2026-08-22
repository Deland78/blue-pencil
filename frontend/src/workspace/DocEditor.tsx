/**
 * DocEditor (GW 3.3 §5.2) — the shared TipTap document-editor core.
 *
 * Extracted verbatim from ManuscriptEditor: TipTap instance + strict schema
 * wiring, load (per-project guard), the debounce/max-wait/single-chain save
 * pipeline with staleness token + 409-rebase + origin reconciliation, teardown
 * flush + beforeunload, the search plugin + snapshot-first replaceAll, and the
 * Snapshot button / save-state bar / skeleton / error states.
 *
 * Parameterized by a DocEditorApi adapter, an extensions set (which carries the
 * Placeholder copy), a testid prefix, load-error copy, and three instance seams
 * (isNonEditTransaction / onSaved / onContentApplied) that let an instance hang
 * its own decoration machinery on the core's autosave cadence. ManuscriptEditor
 * is the manuscript instance; ConceptEditor (PR 3) will be the concept one.
 */
import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { Editor } from '@tiptap/core';
import type { AnyExtension } from '@tiptap/core';
import type { Node as PMNode } from '@tiptap/pm/model';
import type { Transaction } from '@tiptap/pm/state';
import { useEditor, EditorContent } from '@tiptap/react';
import {
  blocksToTiptapDoc,
  tiptapDocToBlocks,
  normalizeOrigin,
  type Block,
  type Origin,
} from './blocks';
import { flashElement, cssEscape } from './galley/gotoCite';
import {
  rebaseBlocks,
  errText,
  ManuscriptApiError,
  type DocVersion,
} from './api';
import type { SearchOptions } from './search/findMatches';
import {
  searchPlugin,
  searchPluginKey,
  computeDocMatches,
  readSearchCount,
  currentMatch,
  activeQuery,
  type SearchCount,
} from './search/searchPlugin';

/** Debounce window after the last keystroke before autosave fires (FDD §2.2). */
export const DEFAULT_DEBOUNCE_MS = 800;
/**
 * Max-wait ceiling on the debounce: a writer in continuous flow (every pause
 * shorter than the debounce) still gets a save at least this often. Without
 * it a pure trailing debounce would accumulate unbounded unsaved text.
 */
const MAX_WAIT_MS = 5000;
/** How long a snapshot toast lingers before auto-dismissing. */
const TOAST_MS = 3200;
/**
 * Word matcher for the live count: non-whitespace runs. Counted with a lazy
 * `matchAll` iterator so counting allocates no per-keystroke `split` array of
 * every word at once — just one small match object at a time.
 */
const WORD_RE = /\S+/g;

type SaveState = 'saved' | 'saving' | 'dirty' | 'error';

/** The minimal document shape the core reads from its api adapter. */
export interface DocEditorDoc {
  blocks?: Block[] | null;
  updated_at?: string | null;
}

/**
 * The HTTP surface an instance plugs into the core. The manuscript instance
 * binds these to getManuscript/saveBlocks/createSnapshot/snapshotBeforeReplaceAll
 * BY DIRECT REFERENCE (tests assert exact call arities on the mocked module).
 * The core preserves the token-optional save arity: it calls
 * `save(pid, blocks, token)` when a token is in hand, `save(pid, blocks)` when
 * not (the Phase-1/2 unconditional-save compat branch).
 */
export interface DocEditorApi {
  get(projectId: string): Promise<DocEditorDoc>;
  save(projectId: string, blocks: Block[], expectedUpdatedAt?: string): Promise<DocEditorDoc>;
  snapshot(projectId: string, name?: string): Promise<DocVersion>;
  snapshotBeforeReplaceAll(projectId: string): Promise<DocVersion>;
}

/**
 * The result of a replace-all: how many spans landed, or why nothing did.
 * `persistWarning` (I2) rides on an ok:true result when the replacement DID
 * apply in the editor but the follow-up save couldn't reach the server.
 */
export type ReplaceAllOutcome =
  | { ok: true; replaced: number; persistWarning?: string }
  | { ok: false; error: string };

/**
 * The imperative find-&-replace surface a search bar drives on a doc editor.
 * Sync methods return the fresh SearchCount (ProseMirror dispatch is sync);
 * `replaceAll` is async because it snapshots FIRST and aborts on failure.
 */
export interface DocSearchHandle {
  setQuery(query: string, opts: SearchOptions): SearchCount;
  next(): SearchCount;
  prev(): SearchCount;
  replaceCurrent(replacement: string): SearchCount;
  replaceAll(replacement: string): Promise<ReplaceAllOutcome>;
  clear(): void;
}

// Shared not-mounted / destroyed-editor sentinel — the wrapper search delegate
// reads it as its fallback (and PR 3's ConceptEditor will too), so it lives here
// as the single source of truth. react-refresh's allowConstantExport only covers
// primitive consts, not an object literal; suppress the HMR-only warning on this
// one shared export rather than duplicate the sentinel per instance.
// eslint-disable-next-line react-refresh/only-export-components
export const EMPTY_SEARCH_COUNT: SearchCount = { current: 0, total: 0, capped: false };

/**
 * The core imperative surface a rail (history restore) drives on the doc editor.
 * `flush` settles any pending autosave and resolves TRUE only when the current
 * editor state made it to the server — FALSE means the save failed, and the
 * caller must NOT overwrite the editor (the unsaved text exists nowhere else).
 * `applyBlocks` swaps the editor's content in-place with autosave fully
 * suppressed — identical to the initial load — so the just-restored doc can't
 * be clobbered by a debounce timer that was pending at restore time.
 * `setEditable` freezes/unfreezes the pen for the restore round-trip, so a
 * keystroke landing between flush-resolve and applyBlocks is rejected rather
 * than silently destroyed versionless.
 */
export interface DocEditorHandle {
  flush(): Promise<boolean>;
  /**
   * `updatedAt` (optional, additive): the doc's fresh staleness token when the
   * caller has it (StoryRail's getManuscript). Omitted → the next save is
   * unconditional (Phase-1/2 compat) and re-adopts the token from its own
   * response.
   */
  applyBlocks(blocks: Block[], updatedAt?: string): void;
  setEditable(editable: boolean): void;
  /**
   * Scroll the doc to a block by id and flash it (a citation chip's gotoCite
   * target). Finds the block's live DOM node — the editor must be the VISIBLE
   * tab when this runs (TipTap/DOM positions are meaningless under display:none;
   * WorkspacePage flips to the manuscript first). Returns true once the block
   * was found + scrolled; false if the id isn't in the current doc (gotoCite
   * polls this to wait for a late target / detect a miss).
   */
  scrollToBlock(blockId: string): boolean;
  /**
   * The full text of the block with the given id, or null when absent — never
   * '' (new, GW3.3). PR 3's commit-section verb reads whole blocks with it.
   */
  getBlockText(blockId: string): string | null;
  /** The find-&-replace surface a search bar drives (GW3 Phase 4). */
  search: DocSearchHandle;
}

export interface DocEditorProps {
  projectId: string;
  /** The instance's HTTP surface (stable identity — module-level const). */
  api: DocEditorApi;
  /** TipTap extension set; carries the Placeholder copy. Must be per-mount-stable. */
  extensions: AnyExtension[];
  /** Overridable so tests can drive the debounce with fake timers. */
  debounceMs?: number;
  /**
   * Fires exactly once per editor instance (when the view is created), with the
   * latest callback read via a ref. NOTE (GW3.3): master re-fired this whenever
   * the callback IDENTITY changed on rerender; the core deliberately fires once
   * per editor now — a parent must not rely on re-invocation when it passes a
   * new onEditorReady function.
   */
  onEditorReady?: (editor: Editor) => void;
  onWordCountChange?: (words: number) => void;
  onSearchCountChange?: (count: SearchCount) => void;
  /** Fires once the load resolves, with whether the doc is empty. */
  onLoaded?: (isEmpty: boolean) => void;
  /** Instance seam: treat a transaction as a non-edit (skip autosave). */
  isNonEditTransaction?: (tr: Transaction) => boolean;
  /** Instance seam: after a successful save has been reconciled. */
  onSaved?: () => void;
  /** Instance seam: after content applied wholesale (load / applyBlocks). */
  onContentApplied?: () => void;
  /** data-testid prefix; default 'bp' reproduces the manuscript testids. */
  testidPrefix?: string;
  /** Load-error lead copy; default names the manuscript. */
  loadErrorLead?: string;
  /**
   * Copy for the 409 "changed under you" conflict banner; defaults to the
   * manuscript wording. PR 3's concept editor names the concept instead, so a
   * mid-conflict banner never blames the wrong document.
   */
  conflictBannerCopy?: string;
  /**
   * Fallback load-error copy when the thrown error isn't a ManuscriptApiError;
   * defaults to the manuscript wording.
   */
  loadErrorFallback?: string;
}

/**
 * Invoke an instance seam (onSaved / onContentApplied / onLoaded) so a throw
 * from an instance's hook can never wedge the core: inside the save chain a
 * rejected promise would be cached in savePromiseRef forever (autosave stuck,
 * flush() rejecting, HistoryRail restores aborting, unhandled rejections per
 * debounce); inside the load try a throw would masquerade as "couldn't load"
 * over successfully-loaded content. Seam contract: instance hooks must not
 * throw — if one does, log it and swallow.
 */
function runInstanceSeam(label: string, fn: () => void): void {
  try {
    fn();
  } catch (err) {
    console.error(
      `[DocEditor] instance seam "${label}" threw and was ignored (seam contract: instance hooks must not throw)`,
      err,
    );
  }
}

export const DocEditor = forwardRef<DocEditorHandle, DocEditorProps>(
  function DocEditor({
    projectId,
    api,
    extensions,
    debounceMs = DEFAULT_DEBOUNCE_MS,
    onEditorReady,
    onWordCountChange,
    onSearchCountChange,
    onLoaded,
    isNonEditTransaction,
    onSaved,
    onContentApplied,
    testidPrefix = 'bp',
    loadErrorLead = "This manuscript wouldn't load.",
    conflictBannerCopy = 'The manuscript changed under you. Reload to reconcile.',
    loadErrorFallback = 'Could not load manuscript',
  }, ref) {
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>('saved');
  const [banner, setBanner] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [snapshotting, setSnapshotting] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  // Refs coordinate the debounce + in-flight-save handshake without stale
  // closures. `applied` gates autosave until the loaded doc is in the editor,
  // so the programmatic initial setContent never counts as a writer edit.
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const savePromiseRef = useRef<Promise<boolean> | null>(null);
  const pendingRef = useRef(false);
  const appliedRef = useRef(false);
  // Local-draft bookkeeping: `dirty` = editor content may differ from the last
  // successful PUT; `firstDirtyAt` drives the max-wait; `editVersion` is a
  // monotonic edit counter so a save knows whether edits landed after it
  // serialized; `lastDoc` is the latest ProseMirror doc (a free immutable
  // reference), kept so the unmount flush can serialize even mid-teardown.
  const dirtyRef = useRef(false);
  const firstDirtyAtRef = useRef<number | null>(null);
  const editVersionRef = useRef(0);
  const lastDocRef = useRef<PMNode | null>(null);
  // The document's staleness token (J8 fix 1b): the `updated_at` last read
  // from a GET/PUT response, echoed on every save so a stale full-array PUT
  // 409s (and rebases) instead of silently deleting blocks a job $push-ed in
  // between. Null = no token in hand → unconditional save (Phase-1/2 compat).
  const tokenRef = useRef<string | null>(null);
  // Latest core callbacks, read via refs so a changed prop identity never
  // re-runs the core's effects (the word-count / search-count / loaded hooks).
  const onWordCountChangeRef = useRef(onWordCountChange);
  onWordCountChangeRef.current = onWordCountChange;
  const onSearchCountChangeRef = useRef(onSearchCountChange);
  onSearchCountChangeRef.current = onSearchCountChange;
  const onLoadedRef = useRef(onLoaded);
  onLoadedRef.current = onLoaded;
  // Instance seams (read via refs so prop-identity churn never re-runs core
  // effects): a non-edit-transaction predicate (skip autosave), and the
  // after-save / after-content-applied hooks an instance hangs its decoration
  // machinery on (the manuscript passes recomputeAnchors to both).
  const isNonEditTransactionRef = useRef(isNonEditTransaction);
  isNonEditTransactionRef.current = isNonEditTransaction;
  const onSavedRef = useRef(onSaved);
  onSavedRef.current = onSaved;
  const onContentAppliedRef = useRef(onContentApplied);
  onContentAppliedRef.current = onContentApplied;
  // onEditorReady is read via a ref too (F5): the core fires it exactly once per
  // editor instance with the latest callback, never re-firing on prop-identity.
  const onEditorReadyRef = useRef(onEditorReady);
  onEditorReadyRef.current = onEditorReady;
  // The api adapter is read through a ref (F1) so effects/callbacks never take
  // it as a reactive dep: an instance binding an INLINE api object (PR 3) would
  // otherwise re-run the load effect (refetch + clobber typing) and the teardown
  // cleanup (spurious fire-and-forget PUTs) on every parent render. The
  // manuscript's adapter is a module const, so this is a no-op for it today.
  const apiRef = useRef(api);
  apiRef.current = api;

  const editor = useEditor({
    extensions,
    content: '',
    editable: false,
    // React 19 concurrent-safe: create the view in an effect, not during render.
    immediatelyRender: false,
  });

  // ---- origin reconciliation ----------------------------------------------

  /**
   * The server claims origins on save: an AI block the writer edits comes back
   * `writer`; an accepted AI fix comes back `ai_edit`. After every successful
   * save we bring the editor's `origin` attrs into line with the RESPONSE
   * manuscript so the blue-pencil tint is honest without a reload.
   *
   * The transaction is attr-ONLY (setNodeMarkup preserves content, marks, and
   * every other attr — id included) and carries two metas: `addToHistory:false`
   * so undo never walks back a server fact, and `bpOriginReconcile:true` so the
   * update handler recognizes it as NOT a writer edit and skips scheduling an
   * autosave. Because that skip means `editVersionRef` is never bumped, the
   * runSave "still clean?" check (editVersion === version) stays true across a
   * reconcile — the save can honestly settle to "Saved". Blocks only in the
   * response, or editor nodes absent from it, are left untouched.
   */
  const reconcileOrigins = useCallback((saved: DocEditorDoc) => {
    // A save can settle after the view is torn down (project switch / unmount):
    // dispatching into a destroyed view throws. Bail before touching state.
    if (!editor || editor.isDestroyed) return;
    const wanted = new Map<string, Origin>();
    for (const b of saved.blocks ?? []) wanted.set(b.id, normalizeOrigin(b.origin));

    const changes: Array<{ pos: number; attrs: Record<string, unknown> }> = [];
    editor.state.doc.descendants((node, pos) => {
      if (!node.isTextblock) return true;
      const blockId = node.attrs.blockId;
      if (typeof blockId !== 'string' || !blockId) return false;
      const target = wanted.get(blockId);
      // Not in the response → leave it alone (never invent an origin).
      if (target !== undefined && node.attrs.origin !== target) {
        changes.push({ pos, attrs: { ...node.attrs, origin: target } });
      }
      return false;
    });
    if (changes.length === 0) return;

    // Attr-only edits never change node sizes, so the positions collected above
    // stay valid as we apply them (same invariant blockIdStamp relies on).
    const tr = editor.state.tr;
    for (const { pos, attrs } of changes) {
      tr.setNodeMarkup(pos, undefined, attrs);
    }
    tr.setMeta('addToHistory', false);
    tr.setMeta('bpOriginReconcile', true);
    editor.view.dispatch(tr);
    // Keep the free doc reference current (still clean — no dirty flip).
    lastDocRef.current = editor.state.doc;
  }, [editor]);

  // ---- live word count (additive, read-only) -------------------------------

  /**
   * Count whitespace-delimited words in the current doc and emit. Counting
   * per-textblock (not doc.textContent) avoids merging adjacent paragraphs into
   * one word, and the lazy `matchAll` iterator avoids a `split` array per
   * keystroke. Called explicitly after load / restore / rebase (which use
   * emitUpdate:false, so they never fire the editor's `update` event) and wired
   * to `update` for writer edits — never before the manuscript has loaded, so
   * the top-bar meter shows nothing (not a "0 words" flash) until the first
   * real count.
   */
  const emitWordCount = useCallback(() => {
    if (!editor || editor.isDestroyed) return;
    let words = 0;
    editor.state.doc.descendants((node) => {
      if (!node.isTextblock) return true;
      const matches = node.textContent.matchAll(WORD_RE);
      for (let r = matches.next(); !r.done; r = matches.next()) words += 1;
      return false;
    });
    onWordCountChangeRef.current?.(words);
  }, [editor]);

  // ---- save pipeline -------------------------------------------------------

  /**
   * Swap the editor's CONTENT (autosave suppressed) without touching the
   * dirty/pending bookkeeping — the 409-rebase adoption path. Unlike
   * `applyBlocks` it deliberately leaves any pending debounce timer alive:
   * when keystrokes landed during the recovery round-trip, that timer is what
   * persists the merged doc.
   */
  const adoptServerDoc = useCallback((blocks: Block[]) => {
    if (!editor || editor.isDestroyed) return;
    appliedRef.current = false;
    editor.commands.setContent(blocksToTiptapDoc(blocks), { emitUpdate: false });
    appliedRef.current = true;
    lastDocRef.current = editor.state.doc;
    // The doc changed wholesale but emitUpdate:false suppressed `update` — keep
    // the meter honest after a rebase adoption.
    emitWordCount();
  }, [editor, emitWordCount]);

  /**
   * Run (or join) the save. Exactly one PUT chain is in flight at a time:
   * calling while one is running marks `pending` and returns the SAME promise,
   * which won't resolve until the chain has re-serialized and settled — so
   * awaiting it always means "current state is on the server (or failed)".
   */
  const runSave = useCallback((): Promise<boolean> => {
    const inFlight = savePromiseRef.current;
    if (inFlight) {
      pendingRef.current = true;
      return inFlight;
    }
    if (!editor) return Promise.resolve(true);
    const chain = (async () => {
      let ok = true;
      do {
        pendingRef.current = false;
        // Everything up to this instant is being serialized now: restart the
        // max-wait clock and snapshot the edit counter.
        const version = editVersionRef.current;
        firstDirtyAtRef.current = null;
        setSaveState('saving');
        const blocks: Block[] = tiptapDocToBlocks(editor.getJSON());
        let saved: DocEditorDoc | null = null;
        let rebased = false;
        try {
          // Token threaded on every save (J8 fix 1b): a stale full-array PUT
          // must 409, never silently delete a just-$push-ed AI section.
          saved = tokenRef.current
            ? await apiRef.current.save(projectId, blocks, tokenRef.current)
            : await apiRef.current.save(projectId, blocks);
          setBanner(null);
        } catch (err) {
          if (err instanceof ManuscriptApiError && err.status === 409) {
            // Stale token: the server gained blocks since our read (an expand/
            // crystallize job landed). Refetch, rebase the serialized doc over
            // the fresh server doc (AI sections survive, writer text sacred),
            // retry ONCE with the fresh token — then stop, honestly.
            try {
              const server = await apiRef.current.get(projectId);
              const merged = rebaseBlocks(server.blocks ?? [], blocks);
              saved = await apiRef.current.save(projectId, merged, server.updated_at ?? undefined);
              rebased = true;
              setBanner(null);
            } catch {
              ok = false;
              setSaveState('error');
              setBanner(conflictBannerCopy);
            }
          } else {
            ok = false;
            setSaveState('error');
            setBanner(
              err instanceof ManuscriptApiError && err.detail
                ? err.detail
                : "Couldn't reach the server. Retry when you're back online.",
            );
          }
        }
        // Reconcile OUTSIDE the try/catch, guarded by success. This is a purely
        // client-side dispatch: were it inside the try, a throw from it would be
        // mistaken for a server save failure (banner + error state) even though
        // the PUT succeeded. attr-only + meta-flagged, so editVersion is not
        // bumped and the clean check below still holds.
        if (ok && saved) {
          tokenRef.current = saved.updated_at ?? null;
          if (rebased) {
            // The editor doc predates the rebase — it lacks the surviving AI
            // section. Adopt the saved doc (autosave suppressed); when
            // keystrokes landed during the recovery round-trip, merge them
            // over it and let their pending debounce persist the merge.
            // (setContent resets the cursor — accepted for this rare race;
            // the text itself is never lost.)
            if (editVersionRef.current === version) {
              adoptServerDoc(saved.blocks ?? []);
            } else {
              const current = tiptapDocToBlocks(editor.getJSON());
              adoptServerDoc(rebaseBlocks(saved.blocks ?? [], current));
            }
          }
          reconcileOrigins(saved);
          // Instance hook at the just-saved point, on the autosave cadence
          // (the manuscript re-verifies its anchors here). Isolated (F2): a
          // throw here must NOT reject the save chain (which savePromiseRef
          // would then cache forever, wedging autosave/flush/restore).
          runInstanceSeam('onSaved', () => onSavedRef.current?.());
        }
        if (ok && !pendingRef.current) {
          if (editVersionRef.current === version) {
            // Nothing changed since serialization: truly clean. Any timer
            // still pending would just re-PUT identical content — cancel it.
            if (timerRef.current) {
              clearTimeout(timerRef.current);
              timerRef.current = null;
            }
            dirtyRef.current = false;
            setSaveState('saved');
          } else {
            // An edit landed while the PUT was in flight; its own debounce
            // timer will save it. The indicator must not claim "Saved".
            setSaveState('dirty');
          }
        }
      } while (ok && pendingRef.current);
      savePromiseRef.current = null;
      return ok;
    })();
    savePromiseRef.current = chain;
    return chain;
  }, [editor, projectId, reconcileOrigins, adoptServerDoc, conflictBannerCopy]);

  const scheduleSave = useCallback(() => {
    dirtyRef.current = true;
    setSaveState('dirty');
    // Trailing debounce with a max-wait ceiling: the timer resets on every
    // keystroke, but once dirtiness has persisted MAX_WAIT_MS the wait clamps
    // to zero and the save fires regardless of typing cadence.
    const now = Date.now();
    if (firstDirtyAtRef.current === null) firstDirtyAtRef.current = now;
    const sinceFirstDirty = now - firstDirtyAtRef.current;
    const wait = Math.min(debounceMs, Math.max(0, MAX_WAIT_MS - sinceFirstDirty));
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      void runSave();
    }, wait);
  }, [runSave, debounceMs]);

  /**
   * Settle everything now: cancel the debounce and save the current state,
   * resolving only when the server has it (or the save failed). Used by
   * Snapshot (must not version stale server blocks) and the banner's Retry.
   */
  const flush = useCallback((): Promise<boolean> => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (dirtyRef.current) return runSave();
    if (savePromiseRef.current) return savePromiseRef.current;
    return Promise.resolve(true);
  }, [runSave]);

  // ---- load document -> editor --------------------------------------------

  useEffect(() => {
    if (!editor) return;
    let active = true;
    setLoaded(false);
    setLoadError(null);
    appliedRef.current = false;
    void (async () => {
      try {
        const ms = await apiRef.current.get(projectId);
        if (!active) return;
        tokenRef.current = ms.updated_at ?? null;
        const blocks: Block[] = Array.isArray(ms.blocks) ? ms.blocks : [];
        // emitUpdate:false — loading the draft must not look like a writer edit.
        editor.commands.setContent(blocksToTiptapDoc(blocks), { emitUpdate: false });
        editor.setEditable(true);
        appliedRef.current = true;
        setSaveState('saved');
        setLoaded(true);
        // Instance hook: content applied wholesale (the manuscript re-anchors
        // the current issues against the freshly-loaded doc). Isolated (F2): a
        // throw here must NOT be caught below as a load failure over the doc we
        // just successfully applied.
        runInstanceSeam('onContentApplied', () => onContentAppliedRef.current?.());
        // First real word count — this is what lights the top-bar meter (the
        // load used emitUpdate:false, so `update` never fired for it).
        emitWordCount();
        // Concept-first entry (GW3 P6 A2): report whether the loaded document
        // is empty (no blocks, or only whitespace) so the galley can open on the
        // Concept doc for a brand-new project. Read via the ref so this effect's
        // deps don't churn on an onLoaded identity change.
        const isEmpty = blocks.length === 0 || blocks.every((b) => !((b.text ?? '') as string).trim());
        // Isolated (F2): same reason as onContentApplied above.
        runInstanceSeam('onLoaded', () => onLoadedRef.current?.(isEmpty));
      } catch (err) {
        if (!active) return;
        setLoadError(
          err instanceof ManuscriptApiError ? err.detail ?? err.message : loadErrorFallback,
        );
      }
    })();
    return () => {
      active = false;
    };
  }, [editor, projectId, reloadKey, emitWordCount, loadErrorFallback]);

  // ---- wire edits -> debounced save ---------------------------------------

  useEffect(() => {
    if (!editor) return;
    const onUpdate = ({ transaction }: { transaction: Transaction }) => {
      if (!appliedRef.current) return; // ignore pre-load / programmatic content
      // Origin reconciliation writes attr-only transactions after a save; they
      // are server facts, not writer edits, so they must not mark dirty or
      // reset the debounce.
      if (transaction.getMeta('bpOriginReconcile')) return;
      // An instance's non-edit transaction (e.g. the manuscript's anchor
      // recompute) pushes decoration-only metadata; it is not a writer edit
      // either (and letting it schedule a save would loop:
      // save → recompute → update → save).
      if (isNonEditTransactionRef.current?.(transaction)) return;
      // Search navigation (setQuery/next/prev/clear) pushes a decoration-only
      // meta transaction — not a writer edit; scheduling a save on it would mark
      // the doc dirty and re-PUT unchanged text. A REPLACE transaction ALSO
      // carries the search meta (kind:'replaced', to advance the active match)
      // but it changes the doc — so gate only on !docChanged, leaving the
      // replace to schedule its save (that IS the claim path).
      if (transaction.getMeta(searchPluginKey) && !transaction.docChanged) return;
      editVersionRef.current += 1;
      lastDocRef.current = editor.state.doc;
      scheduleSave();
    };
    editor.on('update', onUpdate);
    return () => {
      editor.off('update', onUpdate);
    };
  }, [editor, scheduleSave]);

  // Hand the editor to the parent (and tests) exactly once per editor INSTANCE,
  // with the latest callback (read via ref). Master re-fired whenever the
  // onEditorReady identity changed on rerender; the core fires once now (F5) —
  // keying on [editor] alone, reading onEditorReadyRef so a changed callback
  // never re-runs this effect. Zero-behavior for the manuscript (its wrapper
  // already passes a stable handleEditorReady).
  useEffect(() => {
    if (editor) onEditorReadyRef.current?.(editor);
  }, [editor]);

  // ---- live word count: wire to `update` only ------------------------------
  // `update` fires only on a doc-changed transaction (a writer edit) — NOT on
  // the programmatic setContent(emitUpdate:false) loads/restores — so the
  // listener never fires the "0 words" seed. The load / applyBlocks / rebase
  // paths call emitWordCount() explicitly right after they swap content in.
  useEffect(() => {
    if (!editor) return;
    editor.on('update', emitWordCount);
    return () => {
      editor.off('update', emitWordCount);
    };
  }, [editor, emitWordCount]);

  // ---- search decoration plugin (registered once) --------------------------
  useEffect(() => {
    if (!editor) return;
    editor.registerPlugin(searchPlugin());
    return () => {
      editor.unregisterPlugin(searchPluginKey);
    };
  }, [editor]);

  // Keep the galley SearchBar's "k of N" honest as the writer types under an
  // active query. The count can only move on a doc edit or a search meta
  // (set/step/replaced) — never a bare selection change — so we skip those (L)
  // and de-dup identical counts, instead of firing a fresh object per keystroke.
  useEffect(() => {
    if (!editor) return;
    let last: SearchCount | null = null;
    const onAny = ({ transaction }: { transaction: Transaction }) => {
      if (editor.isDestroyed) return;
      if (!activeQuery(editor.state)) {
        last = null;
        return;
      }
      if (!transaction.docChanged && !transaction.getMeta(searchPluginKey)) return;
      const c = readSearchCount(editor.state);
      if (last && last.current === c.current && last.total === c.total && last.capped === c.capped) {
        return;
      }
      last = c;
      onSearchCountChangeRef.current?.(c);
    };
    editor.on('transaction', onAny);
    return () => {
      editor.off('transaction', onAny);
    };
  }, [editor]);

  // ---- imperative find & replace (drives the search plugin) ----------------

  /** Dispatch a search meta (navigation/decoration only) and read back the count. */
  const searchMeta = useCallback(
    (meta: unknown): SearchCount => {
      if (!editor || editor.isDestroyed) return EMPTY_SEARCH_COUNT;
      const tr = editor.state.tr;
      tr.setMeta(searchPluginKey, meta);
      tr.setMeta('addToHistory', false);
      editor.view.dispatch(tr);
      return readSearchCount(editor.state);
    },
    [editor],
  );

  // Scroll the active match (decorated `.bp-search-current` by searchPlugin) into
  // view after a nav step, so Next/Prev follow the match down a long doc (UAT #6).
  // Mirrors scrollToBlock: a DOM query + Element.scrollIntoView, which safely
  // no-ops on a hidden/absent node rather than throwing (unlike coordsAtPos).
  const scrollToCurrentMatch = useCallback(() => {
    if (!editor || editor.isDestroyed) return;
    editor.view.dom
      .querySelector<HTMLElement>('.bp-search-current')
      ?.scrollIntoView({ block: 'center' });
  }, [editor]);

  // The live implementation is rebuilt each render (it closes over `editor` /
  // `projectId` / `flush`); the handle exposed on the ref is a STABLE delegate
  // to it, so consumers keep one identity while always hitting the fresh impl.
  const searchImplRef = useRef<DocSearchHandle>(null as unknown as DocSearchHandle);
  searchImplRef.current = {
    setQuery: (query: string, opts: SearchOptions) =>
      searchMeta({
        kind: 'set',
        query: query.length ? { query, caseSensitive: opts.caseSensitive, wholeWord: opts.wholeWord } : null,
      }),
    next: () => { const c = searchMeta({ kind: 'step', dir: 1 }); scrollToCurrentMatch(); return c; },
    prev: () => { const c = searchMeta({ kind: 'step', dir: -1 }); scrollToCurrentMatch(); return c; },
    clear: () => {
      searchMeta({ kind: 'clear' });
    },
    replaceCurrent: (replacement: string): SearchCount => {
      if (!editor || editor.isDestroyed) return EMPTY_SEARCH_COUNT;
      const m = currentMatch(editor.state);
      if (!m) return readSearchCount(editor.state);
      // A real doc edit that ALSO carries the search meta: insertText makes the
      // change (docChanged → autosave still fires, server claims the AI block),
      // and the `replaced` meta advances the active match to the first one
      // at-or-after the replacement's end — so a second Replace never re-lands
      // on what we just inserted (G1: "cat"→"cats" never becomes "catss").
      const tr = editor.state.tr.insertText(replacement, m.from, m.to);
      tr.setMeta(searchPluginKey, { kind: 'replaced', at: m.from + replacement.length });
      editor.view.dispatch(tr);
      return readSearchCount(editor.state);
    },
    replaceAll: async (replacement: string): Promise<ReplaceAllOutcome> => {
      if (!editor || editor.isDestroyed) return { ok: false, error: 'The editor is not ready.' };
      const query = activeQuery(editor.state);
      if (!query || query.query.length === 0) return { ok: true, replaced: 0 };
      // I1: FLUSH the pending autosave BEFORE snapshotting. The snapshot versions
      // the SERVER's blocks — if the writer's newest keystrokes haven't reached
      // it, the restore point would silently omit them behind a destructive op.
      // A failed flush ABORTS: never replace over an incomplete restore point.
      const flushedFirst = await flush();
      if (!flushedFirst) {
        return {
          ok: false,
          error: "Couldn't save your latest changes before replacing — nothing was changed.",
        };
      }
      if (editor.isDestroyed) return { ok: false, error: 'The editor closed before replacing.' };
      // Snapshot FIRST — a destructive replace-all never runs without a restore
      // point. On snapshot failure we ABORT and mutate nothing.
      try {
        await apiRef.current.snapshotBeforeReplaceAll(projectId);
      } catch (err) {
        return {
          ok: false,
          error: errText(err, "Couldn't snapshot before replacing — nothing was changed."),
        };
      }
      if (editor.isDestroyed) return { ok: false, error: 'The editor closed before replacing.' };
      // Recompute EVERY match uncapped (the 300 decoration cap must not leave
      // matches 301+ unreplaced), then one transaction back-to-front so earlier
      // offsets stay valid → a single undo step.
      const { matches } = computeDocMatches(editor.state.doc, query, Infinity);
      if (matches.length === 0) return { ok: true, replaced: 0 };
      const tr = editor.state.tr;
      for (let i = matches.length - 1; i >= 0; i -= 1) {
        tr.insertText(replacement, matches[i].from, matches[i].to);
      }
      editor.view.dispatch(tr);
      // I2: the replacement HAS applied to the editor. Persist it — but do NOT
      // pretend it rolled back if the save fails. A failed post-replace flush
      // surfaces a distinct persistWarning (text kept locally); the replace count
      // is still honest.
      const persisted = await flush();
      return persisted
        ? { ok: true, replaced: matches.length }
        : {
            ok: true,
            replaced: matches.length,
            persistWarning:
              "Replaced in the editor, but the save didn't reach the server — your text is kept locally until it saves.",
          };
    },
  };

  const stableSearch = useRef<DocSearchHandle>({
    setQuery: (q, o) => searchImplRef.current.setQuery(q, o),
    next: () => searchImplRef.current.next(),
    prev: () => searchImplRef.current.prev(),
    replaceCurrent: (r) => searchImplRef.current.replaceCurrent(r),
    replaceAll: (r) => searchImplRef.current.replaceAll(r),
    clear: () => searchImplRef.current.clear(),
  }).current;

  // Flush on teardown: leaving the workspace (or switching projects) with a
  // debounce pending must not drop the writer's text. Serialize the latest
  // doc synchronously and fire the PUT — fire-and-forget is acceptable here;
  // the doc reference survives even if the editor is being destroyed.
  useEffect(() => {
    return () => {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      if (dirtyRef.current && lastDocRef.current) {
        const blocks = tiptapDocToBlocks(lastDocRef.current.toJSON());
        const token = tokenRef.current;
        // Token even on the teardown PUT: an unconditional save here is exactly
        // the clobber path (a project switch racing an expand $push). On a 409,
        // one refetch+rebase+retry so the final text still lands WITHOUT
        // deleting the freshly-pushed AI section; any further failure is
        // accepted — the page is going away.
        const boundApi = apiRef.current;
        const put = () =>
          void (token ? boundApi.save(projectId, blocks, token) : boundApi.save(projectId, blocks))
            .catch(async (err: unknown) => {
              if (err instanceof ManuscriptApiError && err.status === 409) {
                const server = await boundApi.get(projectId);
                await boundApi.save(
                  projectId, rebaseBlocks(server.blocks ?? [], blocks), server.updated_at ?? undefined,
                );
              }
            })
            .catch(() => {
              /* page is going away; the banner can't help anymore */
            });
        // Sequence behind any in-flight PUT: fired concurrently, the server
        // could apply the OLDER payload last and stale content would win.
        const inFlight = savePromiseRef.current;
        if (inFlight) void inFlight.then(put, put);
        else put();
      }
      dirtyRef.current = false;
      pendingRef.current = false;
      firstDirtyAtRef.current = null;
      lastDocRef.current = null;
    };
  }, [projectId]);

  // While unsaved text exists (dirty, saving, or save failed), warn on tab
  // close / hard navigation; removed as soon as the state is clean.
  useEffect(() => {
    if (saveState === 'saved') return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [saveState]);

  // ---- snapshot ------------------------------------------------------------

  const onSnapshot = useCallback(async () => {
    if (snapshotting) return;
    setSnapshotting(true);
    try {
      // The snapshot endpoint versions the SERVER's blocks — flush any dirty
      // editor state first so the version can't silently omit fresh text.
      const flushed = await flush();
      if (!flushed) {
        setToast("Snapshot canceled — your latest changes couldn't be saved first.");
        return;
      }
      const version: DocVersion = await apiRef.current.snapshot(projectId);
      setToast(`Snapshot saved — ${version.name || `version ${version.number}`}`);
    } catch (err) {
      setToast(
        err instanceof ManuscriptApiError && err.detail
          ? `Snapshot failed — ${err.detail}`
          : "Snapshot failed — couldn't reach the server.",
      );
    } finally {
      setSnapshotting(false);
    }
  }, [projectId, snapshotting, flush]);

  // Auto-dismiss the toast.
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), TOAST_MS);
    return () => clearTimeout(t);
  }, [toast]);

  // Retry re-PUTs the CURRENT editor state (including anything typed after
  // the failure) — flush cancels the debounce and saves now.
  const retry = useCallback(() => {
    void flush();
  }, [flush]);

  // ---- imperative surface for the history rail (restore) -------------------

  /**
   * Swap the editor's content in-place with autosave fully suppressed — the
   * SAME sequence the initial load uses (cancel any pending debounce, re-gate
   * the applied guard around a setContent with emitUpdate:false, clear the
   * dirty/pending bookkeeping). A debounce timer pending at restore time is
   * cancelled here (and by the flush the rail runs first), so it can never fire
   * a stale PUT of the pre-restore doc over the just-restored one.
   */
  const applyBlocks = useCallback((blocks: Block[], updatedAt?: string) => {
    if (!editor) return;
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    // The server doc moved under us wholesale — adopt its fresh token when the
    // caller has it (StoryRail passes getManuscript's). Without it the token
    // clears, the next save is unconditional (Phase-1/2 compat) and re-adopts
    // the token from its own response.
    tokenRef.current = updatedAt ?? null;
    appliedRef.current = false;
    editor.commands.setContent(blocksToTiptapDoc(blocks), { emitUpdate: false });
    editor.setEditable(true);
    appliedRef.current = true;
    dirtyRef.current = false;
    pendingRef.current = false;
    firstDirtyAtRef.current = null;
    lastDocRef.current = editor.state.doc;
    setBanner(null);
    setSaveState('saved');
    // A restore can land while the editor sits in its load-error (or still-
    // loading) state — the applied blocks ARE the manuscript now, so the
    // error panel must yield to them and the toolbar must come alive.
    setLoadError(null);
    setLoaded(true);
    // Instance hook: content applied wholesale (the manuscript re-anchors
    // against the newly-applied blocks — positions changed wholesale).
    // Isolated (F2): a throw must not abort the restore mid-swap.
    runInstanceSeam('onContentApplied', () => onContentAppliedRef.current?.());
    // Restore swaps content with emitUpdate:false — recount for the meter.
    emitWordCount();
  }, [editor, emitWordCount]);

  /**
   * Scroll to a block by id and flash it (a citation chip's document target).
   * Queries the block's live DOM node by the `data-block-id` the schema stamps —
   * robust to whether an anchor decoration exists for it. No-op if absent.
   */
  const scrollToBlock = useCallback(
    (blockId: string): boolean => {
      if (!editor || editor.isDestroyed) return false;
      const el = editor.view.dom.querySelector<HTMLElement>(
        `[data-block-id="${cssEscape(blockId)}"]`,
      );
      // Report whether the block was found — gotoCite polls this so it can wait
      // for a late-arriving target and, on a definitive miss, show a notice.
      if (!el) return false;
      el.scrollIntoView({ block: 'center' });
      flashElement(el);
      return true;
    },
    [editor],
  );

  /**
   * The full text of the block with the given id, or null when it isn't in the
   * current doc. State-walk (not DOM query): correct even while the editor tab
   * is display:none. PR 3's commit-section verb reads whole blocks with this.
   */
  const getBlockText = useCallback(
    (blockId: string): string | null => {
      if (!editor || editor.isDestroyed) return null;
      let found: string | null = null;
      editor.state.doc.descendants((node) => {
        if (found !== null) return false;
        if (!node.isTextblock) return true;
        if (node.attrs.blockId === blockId) {
          found = node.textContent;
        }
        return false;
      });
      return found;
    },
    [editor],
  );

  useImperativeHandle(
    ref,
    () => ({
      // Expose the internal flush verbatim: its boolean IS the contract —
      // false = the current text never reached the server; do not overwrite.
      flush,
      applyBlocks,
      setEditable: (editable: boolean) => {
        // emitUpdate=false: freezing/unfreezing is not a writer edit — the
        // default update event would schedule a pointless autosave.
        editor?.setEditable(editable, false);
      },
      scrollToBlock,
      getBlockText,
      search: stableSearch,
    }),
    [flush, applyBlocks, editor, scrollToBlock, getBlockText, stableSearch],
  );

  // ---- render --------------------------------------------------------------

  if (loadError) {
    return (
      <div className="bp-editor-shell" data-testid={`${testidPrefix}-editor-slot`}>
        <div className="bp-ms-error" role="alert">
          <span className="bp-ms-error-mark" aria-hidden="true">!</span>
          <div>
            <p className="bp-ms-error-lead">{loadErrorLead}</p>
            <p className="bp-detail">{loadError}</p>
          </div>
          <button
            type="button"
            className="bp-ms-linkbtn"
            onClick={() => setReloadKey((k) => k + 1)}
          >
            Try again
          </button>
        </div>
      </div>
    );
  }

  const statusLabel =
    saveState === 'saving'
      ? 'Saving…'
      : saveState === 'dirty'
        ? 'Unsaved changes'
        : saveState === 'error'
          ? 'Save paused'
          : 'Saved';

  return (
    <div className="bp-editor-shell" data-testid={`${testidPrefix}-editor-slot`}>
      <div className="bp-ms-bar">
        <span
          className={`bp-ms-status bp-ms-status-${saveState}`}
          data-testid={`${testidPrefix}-save-state`}
          aria-live="polite"
        >
          <span className="bp-ms-status-dot" aria-hidden="true" />
          {statusLabel}
        </span>
        <button
          type="button"
          className="bp-ms-snapshot"
          onClick={() => void onSnapshot()}
          disabled={snapshotting || !loaded}
        >
          {snapshotting ? 'Snapshotting…' : 'Snapshot'}
        </button>
      </div>

      {banner && (
        <div className="bp-save-banner" role="alert" data-testid={`${testidPrefix}-save-banner`}>
          <span className="bp-save-banner-text">
            {banner}
            {' '}
            {/* FDD §2.1 / §2.2: the save-failure banner always carries the
                local-draft guarantee, verbatim, so the writer knows nothing
                typed has been lost. */}
            <span className="bp-save-banner-guarantee">Your text is kept locally until saved.</span>
          </span>
          <button type="button" className="bp-ms-linkbtn" onClick={retry}>
            Retry
          </button>
        </div>
      )}

      {!loaded && !editor?.isEditable && (
        <div className="bp-ms-skeleton" data-testid={`${testidPrefix}-editor-skeleton`} aria-hidden="true">
          <span className="bp-skel-line bp-w-80" />
          <span className="bp-skel-line bp-w-60" />
          <span className="bp-skel-line bp-w-80" />
          <span className="bp-skel-line bp-w-40" />
        </div>
      )}

      <EditorContent editor={editor} className="bp-editor" data-testid={`${testidPrefix}-editor`} />

      {toast && (
        <div className="bp-toast" role="status" data-testid={`${testidPrefix}-toast`}>
          {toast}
        </div>
      )}
    </div>
  );
  },
);

DocEditor.displayName = 'DocEditor';
