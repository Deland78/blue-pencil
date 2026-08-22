/**
 * ConceptDocEditor — the concept instance of the shared DocEditor core
 * (GW 3.3 §5.2/§5.4/§5.5). The core owns the pen: TipTap over the concept
 * schema (conceptExtensions — data-pid/data-doc identity + the concept
 * Placeholder), load/autosave/snapshot, search, and the empty/loading/error
 * states. This file is a THIN instance — the manuscript wrapper minus its
 * exclusive features (review anchors, word-count meter, lastBlockId, onLoaded):
 * it binds the concept HTTP surface and renders the concept paper page around
 * the core.
 *
 * Nothing mounts this yet — PR 3a ships it inert (build-then-swap, the PR-2
 * DocEditor precedent); PR 3b's galley swap mounts it and wires the search
 * controller, commit-section verb, and symmetric flush.
 */
import { forwardRef, useImperativeHandle, useRef, useState } from 'react';
import type { Editor } from '@tiptap/core';
import { conceptExtensions } from './blocks';
import {
  getConcept,
  saveConceptBlocks,
  createSnapshot,
  snapshotBeforeReplaceAll,
} from './api';
import type { SearchCount } from './search/searchPlugin';
import {
  DocEditor,
  EMPTY_SEARCH_COUNT,
  type DocEditorApi,
  type DocEditorHandle,
  type DocSearchHandle,
} from './DocEditor';

/**
 * The concept's HTTP surface plugged into the core (§5.4). Unlike the
 * manuscript's by-reference binding, `save` is a thin wrapper because the
 * concept's PUT REQUIRES `expected_updated_at` (a 422 without it), yet the core
 * preserves a token-less 2-arg `save(pid, blocks)` compat branch. With no token
 * in hand (a History restore that didn't pass `updatedAt`), the adapter SELF-HEALS:
 * re-read the doc and save against ITS fresh token — a conditional save on
 * "now", still CAS-guarded, never an unconditional clobber. In practice the
 * token is always present (the concept GET always returns `updated_at`; the 409
 * path re-reads); the self-heal is the honest guard. `snapshot` /
 * `snapshotBeforeReplaceAll` pass `doc='concept'` so versions land in the
 * concept's own pool. Module-level const → stable identity (the core reads it
 * via a ref, so an inline object would be safe too, but a const is cleaner).
 */
const conceptDocApi: DocEditorApi = {
  get: getConcept,
  save: async (pid, blocks, token) =>
    saveConceptBlocks(pid, blocks, token ?? (await getConcept(pid)).updated_at),
  snapshot: (pid, name) => createSnapshot(pid, name, 'concept'),
  snapshotBeforeReplaceAll: (pid) => snapshotBeforeReplaceAll(pid, 'concept'),
};

/** The concept editor's imperative surface — the core handle verbatim (no
 *  manuscript-exclusive scrollToIssue/lastBlockId). The History dock's
 *  Concept-scope restore drives applyBlocks/flush through this. */
export type ConceptDocEditorHandle = DocEditorHandle;

export interface ConceptDocEditorProps {
  projectId: string;
  /** Overridable so tests can drive the debounce with fake timers. */
  debounceMs?: number;
  /** Concept match-count changes under an active galley search (PR 3b). */
  onSearchCountChange?: (count: SearchCount) => void;
  /** Fires once the editor instance exists (parent access / tests). */
  onEditorReady?: (editor: Editor) => void;
  /**
   * Fires when a load resolves (fresh doc in the editor, search plugin already
   * registered). The galley re-applies an already-open search query here — a
   * first concept visit with the bar open mounts this editor in the same commit
   * that re-applies the query, when the TipTap view + search plugin don't yet
   * exist, so that first apply bails to EMPTY (X2). `isEmpty` is passed through
   * from the core for parity but the galley ignores it.
   */
  onLoaded?: (isEmpty: boolean) => void;
}

export const ConceptDocEditor = forwardRef<ConceptDocEditorHandle, ConceptDocEditorProps>(
  function ConceptDocEditor(
    { projectId, debounceMs, onSearchCountChange, onEditorReady, onLoaded },
    ref,
  ) {
    const coreRef = useRef<DocEditorHandle>(null);
    // Extensions are per-mount-stable: a fresh array per render must never reach
    // useEditor (TipTap creates the editor once per deps).
    const [extensions] = useState(() => conceptExtensions());

    // Stable search delegate: one identity for consumers, always the live core.
    // Null-safe: a call after teardown degrades to the empty count / not-ready
    // outcome — never a throw (mirrors ManuscriptEditor).
    const stableSearch = useRef<DocSearchHandle>({
      setQuery: (q, o) => coreRef.current?.search.setQuery(q, o) ?? EMPTY_SEARCH_COUNT,
      next: () => coreRef.current?.search.next() ?? EMPTY_SEARCH_COUNT,
      prev: () => coreRef.current?.search.prev() ?? EMPTY_SEARCH_COUNT,
      replaceCurrent: (r) => coreRef.current?.search.replaceCurrent(r) ?? EMPTY_SEARCH_COUNT,
      replaceAll: (r) =>
        coreRef.current?.search.replaceAll(r) ??
        Promise.resolve({ ok: false as const, error: 'The editor is not ready.' }),
      clear: () => coreRef.current?.search.clear(),
    }).current;

    useImperativeHandle(
      ref,
      () => ({
        flush: () => coreRef.current?.flush() ?? Promise.resolve(true),
        applyBlocks: (blocks, updatedAt) => coreRef.current?.applyBlocks(blocks, updatedAt),
        setEditable: (editable) => coreRef.current?.setEditable(editable),
        scrollToBlock: (blockId) => coreRef.current?.scrollToBlock(blockId) ?? false,
        getBlockText: (blockId) => coreRef.current?.getBlockText(blockId) ?? null,
        search: stableSearch,
      }),
      [stableSearch],
    );

    // The concept paper page (the header ConceptGalleyDoc owned). data-doc on the
    // article is harmless — it has no data-pid, so gotoCite's two-attr selector
    // can't false-hit it, and it keeps the ancestor data-doc fallback for any
    // non-node selection edge.
    return (
      <article className="bp-paper bp-galley-paper" data-doc="concept">
        <header className="bp-ms-head">
          <div className="bp-kicker">The concept</div>
          <h1>Concept</h1>
        </header>
        <DocEditor
          ref={coreRef}
          projectId={projectId}
          api={conceptDocApi}
          extensions={extensions}
          debounceMs={debounceMs}
          onEditorReady={onEditorReady}
          onSearchCountChange={onSearchCountChange}
          onLoaded={onLoaded}
          testidPrefix="bp-concept"
          loadErrorLead="This concept wouldn't load."
          conflictBannerCopy="The concept changed under you. Reload to reconcile."
          loadErrorFallback="Could not load concept"
        />
      </article>
    );
  },
);

ConceptDocEditor.displayName = 'ConceptDocEditor';
