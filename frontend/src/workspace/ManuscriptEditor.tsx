/**
 * ManuscriptEditor — the manuscript instance of the shared DocEditor core
 * (GW 3.3 §5.2). The core owns the pen: TipTap over the strict schema,
 * load/autosave/snapshot, search, and the empty-manuscript Placeholder line
 * ("Start writing — or bring a passage to the table.", configured in
 * manuscriptExtensions). This file layers the manuscript-exclusive features:
 * review-anchor decorations + scrollToIssue, lastBlockId ("Continue from
 * here" gating), and the onLoaded(isEmpty) concept-first flip.
 */
import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import type { Editor } from '@tiptap/core';
import { Plugin, PluginKey, type Transaction } from '@tiptap/pm/state';
import { DecorationSet } from '@tiptap/pm/view';
import { manuscriptExtensions } from './blocks';
import { computeAnchorDecorations } from './anchors';
import {
  getManuscript,
  saveBlocks,
  createSnapshot,
  snapshotBeforeReplaceAll,
  type Issue,
} from './api';
import type { SearchCount } from './search/searchPlugin';
import {
  DocEditor,
  EMPTY_SEARCH_COUNT,
  type DocEditorApi,
  type DocEditorHandle,
  type DocSearchHandle,
} from './DocEditor';

export type { DocSearchHandle as ManuscriptSearchHandle } from './DocEditor';
export type { ReplaceAllOutcome } from './DocEditor';

/**
 * ProseMirror plugin key for the review-anchor decorations. The set is pushed
 * in wholesale on recompute (meta) and mapped through edits between recomputes.
 */
const anchorPluginKey = new PluginKey<DecorationSet>('bpReviewAnchors');

/**
 * The manuscript's HTTP surface, bound BY DIRECT REFERENCE: the golden test
 * suite mocks './api' and asserts exact call arities — createSnapshot('p1')
 * exactly; saveBlocks token threading via the 3-arg shape — so lambda wrappers
 * would break those assertions.
 */
const manuscriptDocApi: DocEditorApi = {
  get: getManuscript,
  save: saveBlocks,
  snapshot: createSnapshot,
  snapshotBeforeReplaceAll,
};

export interface ManuscriptEditorProps {
  projectId: string;
  /** Overridable so tests can drive the debounce with fake timers. */
  debounceMs?: number;
  /** Fires once the editor instance exists (parent access / tests). */
  onEditorReady?: (editor: Editor) => void;
  /** Review issues to anchor into the manuscript (Task 8). */
  issues?: Issue[];
  /** A writer clicked an anchored span in the manuscript — focus its card. */
  onAnchorClick?: (issueId: string) => void;
  /** Re-verify results at autosave cadence: which anchors have gone stale. */
  onAnchorsComputed?: (staleIssueIds: string[]) => void;
  /** Live client-side word count (load / edit / restore / rebase). */
  onWordCountChange?: (words: number) => void;
  /** Manuscript match-count changes under an active search query. */
  onSearchCountChange?: (count: SearchCount) => void;
  /** Fires once the manuscript load resolves, with whether it is empty —
   *  drives the concept-first initial tab (GW3 P6 A2). */
  onLoaded?: (isEmpty: boolean) => void;
}

/** The manuscript's imperative surface: the core handle + anchor navigation
 *  (scrollToIssue) + lastBlockId ("Continue from here" end-of-draft gating). */
export interface ManuscriptEditorHandle extends DocEditorHandle {
  /** Scroll the manuscript to an issue's anchored span (rail → editor). */
  scrollToIssue(issueId: string): void;
  /** The id of the LAST top-level block, or null when the editor isn't ready. */
  lastBlockId(): string | null;
}

export const ManuscriptEditor = forwardRef<ManuscriptEditorHandle, ManuscriptEditorProps>(
  function ManuscriptEditor({
    projectId,
    debounceMs,
    onEditorReady,
    issues,
    onAnchorClick,
    onAnchorsComputed,
    onWordCountChange,
    onSearchCountChange,
    onLoaded,
  }, ref) {
    const coreRef = useRef<DocEditorHandle>(null);
    // editorRef mirrors the editor state but is written SYNCHRONOUSLY in
    // handleEditorReady (before the setEditor re-render commits), so an anchor
    // recompute driven from the core's load continuation on a fast-resolving
    // GET — which can run before that commit — reads a live editor here instead
    // of the still-null state (F3). editor state is kept for the effects/handle.
    const editorRef = useRef<Editor | null>(null);
    const [editor, setEditor] = useState<Editor | null>(null);
    // Extensions are per-mount-stable: a fresh array per render must never
    // reach useEditor (TipTap creates the editor once per deps).
    const [extensions] = useState(() => manuscriptExtensions());

    // Latest anchor inputs + callbacks, read by the recompute + click plugin
    // so neither closes over a stale prop (the plugin registers exactly once).
    const issuesRef = useRef<Issue[]>(issues ?? []);
    issuesRef.current = issues ?? [];
    const onAnchorClickRef = useRef(onAnchorClick);
    onAnchorClickRef.current = onAnchorClick;
    const onAnchorsComputedRef = useRef(onAnchorsComputed);
    onAnchorsComputedRef.current = onAnchorsComputed;
    const onEditorReadyRef = useRef(onEditorReady);
    onEditorReadyRef.current = onEditorReady;

    const handleEditorReady = useCallback((e: Editor) => {
      // Ref first, synchronously — before setEditor — so recomputeAnchors sees
      // the live editor even if the core's load continuation fires before this
      // re-render commits (F3: preserves master's anchors-before-onLoaded order).
      editorRef.current = e;
      setEditor(e);
      onEditorReadyRef.current?.(e);
    }, []);

    // ---- review anchors (manuscript-exclusive) ---------------------------

    /**
     * Re-verify every issue anchor against the CURRENT doc and push the resulting
     * decoration set into the plugin. Called at autosave cadence (issues change,
     * load, applyBlocks, and after each successful save) — never per keystroke;
     * between recomputes the plugin maps the existing set through edits. The tr
     * carries the plugin meta + addToHistory:false so the update handler skips it
     * (not a writer edit) and undo never walks it back.
     */
    const recomputeAnchors = useCallback(() => {
      // Read the editor from the ref (handleEditorReady sets it synchronously),
      // not the `editor` state, so a recompute from the core's load continuation
      // before the setEditor commit still anchors the loaded doc (F3). The
      // callback is now identity-stable — the issues effect below keys on the
      // `editor` state instead of this callback's identity for its catch-up.
      const ed = editorRef.current;
      if (!ed || ed.isDestroyed) return;
      const { decorations, staleIssueIds } = computeAnchorDecorations(
        issuesRef.current,
        ed.state,
      );
      const tr = ed.state.tr;
      tr.setMeta(anchorPluginKey, decorations);
      tr.setMeta('addToHistory', false);
      ed.view.dispatch(tr);
      onAnchorsComputedRef.current?.(staleIssueIds);
    }, []);

    // ---- review-anchor decorations plugin (registered once) --------------
    useEffect(() => {
      if (!editor) return;
      const plugin = new Plugin<DecorationSet>({
        key: anchorPluginKey,
        state: {
          init: () => DecorationSet.empty,
          apply(tr, old) {
            const pushed = tr.getMeta(anchorPluginKey) as DecorationSet | undefined;
            if (pushed) return pushed;
            // Between recomputes, keep positions valid as the writer edits.
            return old.map(tr.mapping, tr.doc);
          },
        },
        props: {
          decorations(state) {
            return anchorPluginKey.getState(state);
          },
          // A click inside an anchored span focuses that issue's card. We fire the
          // callback but return false so the cursor still lands where clicked.
          handleClick(view, pos) {
            const set = anchorPluginKey.getState(view.state);
            const hit = set?.find(pos, pos) ?? [];
            const issueId = hit.length ? (hit[0].spec?.issueId as string | undefined) : undefined;
            if (issueId) onAnchorClickRef.current?.(issueId);
            return false;
          },
        },
      });
      editor.registerPlugin(plugin);
      return () => {
        editor.unregisterPlugin(anchorPluginKey);
      };
    }, [editor]);

    // Recompute when the issue set changes, and — keyed on the `editor` state —
    // once the editor becomes ready. That editor-ready run fires AFTER the
    // plugin-registration effect above (same commit, source order), so the
    // decorations repaint against a registered plugin — the §4 catch-up. Since
    // recomputeAnchors is now identity-stable (reads editorRef), `editor` is the
    // trigger here rather than the callback identity (which drove it in master).
    useEffect(() => {
      if (!editor) return;
      recomputeAnchors();
    }, [issues, editor, recomputeAnchors]);

    /**
     * Scroll the manuscript to an issue's anchored span (rail → editor). Reads the
     * live decoration set and scrolls the span's DOM node into view WITHOUT moving
     * the writer's cursor. A no-op if the anchor isn't currently decorated (stale
     * or general note).
     */
    const scrollToIssue = useCallback(
      (issueId: string) => {
        if (!editor || editor.isDestroyed) return;
        const set = anchorPluginKey.getState(editor.state);
        if (!set) return;
        const found = set.find(undefined, undefined, (spec) => spec?.issueId === issueId);
        if (found.length === 0) return;
        const dom = editor.view.domAtPos(found[0].from);
        const node = dom.node;
        const el = node.nodeType === Node.TEXT_NODE ? node.parentElement : (node as HTMLElement);
        el?.scrollIntoView({ block: 'center' });
      },
      [editor],
    );

    // The id of the LAST top-level block in the doc — the selection toolbar reads
    // it to know whether a selection sits at the very end (where an append lands),
    // so "Continue from here" only offers when the intent can't be misplaced (J).
    const lastBlockId = useCallback((): string | null => {
      if (!editor || editor.isDestroyed) return null;
      const doc = editor.state.doc;
      const last = doc.childCount > 0 ? doc.child(doc.childCount - 1) : null;
      const bid = last?.attrs?.blockId;
      return typeof bid === 'string' && bid ? bid : null;
    }, [editor]);

    /** Anchor-recompute transactions are decoration-only server-fact pushes —
     *  never writer edits; the core must not schedule an autosave for them
     *  (save → recompute → update → save would loop). */
    const isAnchorMeta = useCallback(
      (tr: Transaction) => Boolean(tr.getMeta(anchorPluginKey)),
      [],
    );

    // Stable search delegate: one identity for consumers, always the live
    // core. Null-safe: a call after teardown degrades to the empty count /
    // not-ready outcome, exactly as today's destroyed-editor guards do —
    // never a throw.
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
        scrollToIssue,
        lastBlockId,
      }),
      [scrollToIssue, lastBlockId, stableSearch],
    );

    return (
      <DocEditor
        ref={coreRef}
        projectId={projectId}
        api={manuscriptDocApi}
        extensions={extensions}
        debounceMs={debounceMs}
        onEditorReady={handleEditorReady}
        onWordCountChange={onWordCountChange}
        onSearchCountChange={onSearchCountChange}
        onLoaded={onLoaded}
        isNonEditTransaction={isAnchorMeta}
        onSaved={recomputeAnchors}
        onContentApplied={recomputeAnchors}
      />
    );
  },
);

ManuscriptEditor.displayName = 'ManuscriptEditor';
