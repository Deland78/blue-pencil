/**
 * useTextSelection (GW3 Phase 1, "The Desk", Task 6).
 *
 * Watches the native document selection and resolves it to a source-aware
 * fragment the Table can act on — porting the prototype's `handleSelection`:
 * walk up from the selection's anchor node to the nearest host, read its
 * identity, and expose `{ doc, blockId | pid, text, rect }`. Selections that
 * land outside both a galley doc host and a manuscript block, or that are
 * empty/whitespace, collapse to `null` (the toolbar then hides).
 *
 * Two host contracts (GW3.3: the Concept is now a TipTap DocEditor too, so the
 * old focused-textarea/input path is retired — both writable docs are native
 * ProseMirror selections):
 *  - Galley docs render `[data-pid]` + `[data-doc]` (Task 5). `pid` is the
 *    fragment id; `blockId` is null. The Concept editor's nodes carry BOTH
 *    `data-pid` and `data-block-id` (same value) + `data-doc="concept"`, so they
 *    resolve through THIS branch (`hostFor` hits `[data-pid]` first).
 *  - The manuscript is a ProseMirror doc whose block nodes carry the id the
 *    TipTap schema stamps as `data-block-id` (see `workspace/blocks.ts`:
 *    the `blockId` node attribute renders to `data-block-id`). `doc` is
 *    'manuscript'; `blockId` is that id.
 *
 * MULTI-BLOCK DISCIPLINE: a drag that starts in one block and ends in another
 * is attributed to the ANCHOR block only, and its text is clamped to the anchor
 * block's portion — the persisted quote must never claim text its cited block
 * doesn't contain.
 *
 * LIFECYCLE: the selection is (re)read on `mouseup`, on a DEBOUNCED
 * `selectionchange` (so keyboard Shift+arrow selections surface without a
 * mouseup), and cleared on scroll of any container (a capture-phase scroll
 * listener) so the floating toolbar never strands over moved content.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

/** DOM attribute a galley doc stamps on each quotable fragment (Task 5). */
export const GALLEY_PID_ATTR = 'data-pid';
/** DOM attribute a galley doc stamps to name its source doc (Task 5). */
export const GALLEY_DOC_ATTR = 'data-doc';
/**
 * DOM attribute the manuscript editor stamps on each block. This is the exact
 * attribute the TipTap schema emits — `workspace/blocks.ts` `renderHTML` maps
 * the `blockId` node attr to `data-block-id`. Do not change one without the
 * other or selection resolution silently breaks.
 */
export const MANUSCRIPT_BLOCK_ATTR = 'data-block-id';

export interface TextSelection {
  /** Source doc key ('manuscript' for the editor; `data-doc` for galley docs). */
  doc: string;
  /** Manuscript block id, or null for galley docs. */
  blockId: string | null;
  /** Galley paragraph id; absent for the manuscript. */
  pid?: string;
  /** The selected text, trimmed. */
  text: string;
  /** The selection's bounding rect (viewport coords) for popover placement. */
  rect: DOMRect;
}

/** The resolved selection minus geometry — the part `resolveSelection` computes. */
export type ResolvedSelection = Omit<TextSelection, 'rect'>;

/** Walk up from any node to the nearest Element (skips text/other nodes). */
function toElement(node: Node | null): Element | null {
  let current: Node | null = node;
  while (current && current.nodeType !== Node.ELEMENT_NODE) current = current.parentNode;
  return current as Element | null;
}

/** A resolved host: the fragment's owning element + its identity (minus text). */
interface HostMatch {
  host: Element;
  identity: Omit<ResolvedSelection, 'text'>;
}

/**
 * Resolve the nearest quotable host of an element: a galley `[data-pid]`
 * fragment (with its `[data-doc]`), else a manuscript `[data-block-id]` block.
 * Null when the element is in neither.
 */
function hostFor(el: Element | null): HostMatch | null {
  if (!el) return null;
  const pidHost = el.closest(`[${GALLEY_PID_ATTR}]`);
  if (pidHost) {
    const pid = pidHost.getAttribute(GALLEY_PID_ATTR) || undefined;
    const doc =
      pidHost.getAttribute(GALLEY_DOC_ATTR) ??
      pidHost.closest(`[${GALLEY_DOC_ATTR}]`)?.getAttribute(GALLEY_DOC_ATTR) ??
      'unknown';
    return { host: pidHost, identity: { doc, blockId: null, pid } };
  }
  const blockHost = el.closest(`[${MANUSCRIPT_BLOCK_ATTR}]`);
  if (blockHost) {
    return {
      host: blockHost,
      identity: { doc: 'manuscript', blockId: blockHost.getAttribute(MANUSCRIPT_BLOCK_ATTR) },
    };
  }
  return null;
}

/**
 * Clamp a multi-block selection's text to just the portion inside `host` — the
 * intersection of the selection's range with the host's contents. Returns null
 * if the geometry can't be computed (jsdom fallback), letting the caller keep
 * the full text rather than throw.
 */
function clampTextToHost(sel: Selection, host: Element): string | null {
  try {
    if (sel.rangeCount === 0) return null;
    const range = sel.getRangeAt(0); // normalized to document order (start ≤ end)
    const hostRange = host.ownerDocument.createRange();
    hostRange.selectNodeContents(host);
    const clipped = host.ownerDocument.createRange();
    // start = the later of the selection start and the host start
    if (range.compareBoundaryPoints(Range.START_TO_START, hostRange) >= 0) {
      clipped.setStart(range.startContainer, range.startOffset);
    } else {
      clipped.setStart(hostRange.startContainer, hostRange.startOffset);
    }
    // end = the earlier of the selection end and the host end
    if (range.compareBoundaryPoints(Range.END_TO_END, hostRange) <= 0) {
      clipped.setEnd(range.endContainer, range.endOffset);
    } else {
      clipped.setEnd(hostRange.endContainer, hostRange.endOffset);
    }
    return clipped.toString().trim();
  } catch {
    return null;
  }
}

/**
 * Resolve a native `Selection` to a source-aware fragment, or null when it is
 * empty/whitespace or falls outside any known host. Attributes to the ANCHOR
 * host; if the focus lands in a different host (a multi-block drag), the text is
 * clamped to the anchor block's portion so the quote never lies about its
 * source. Pure and side-effect free so it can be unit-tested with a hand-built
 * Selection.
 */
export function resolveSelection(sel: Selection | null): ResolvedSelection | null {
  if (!sel || sel.isCollapsed) return null;
  let text = sel.toString().trim();
  if (!text) return null;

  const anchor = hostFor(toElement(sel.anchorNode));
  if (!anchor) return null;

  // Multi-block guard: if the focus is in a different host, keep only the anchor
  // block's portion of the text.
  const focus = hostFor(toElement(sel.focusNode));
  if (focus && focus.host !== anchor.host) {
    const clamped = clampTextToHost(sel, anchor.host);
    if (clamped) text = clamped;
  }

  return { ...anchor.identity, text };
}

const ZERO_RECT: DOMRect = {
  top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0,
  toJSON: () => ({}),
};

function selectionRect(sel: Selection): DOMRect {
  try {
    if (sel.rangeCount > 0) return sel.getRangeAt(0).getBoundingClientRect();
  } catch {
    /* jsdom / detached range — fall through to zero rect */
  }
  return ZERO_RECT;
}

export interface UseTextSelection {
  /** The current resolved selection, or null when there is none. */
  selection: TextSelection | null;
  /** Clear the native selection and hide (called after a fragment is taken). */
  clear: () => void;
}

/** Debounce window for the keyboard-driven `selectionchange` re-read (ms). */
const SELECTION_DEBOUNCE_MS = 150;

/**
 * Read the current native document selection and resolve it. Null when there is
 * nothing quotable selected. (GW3.3: both writable docs are ProseMirror now, so
 * there is no longer a focused-input path to check first.)
 */
function readActiveSelection(): TextSelection | null {
  const sel = window.getSelection();
  const resolved = resolveSelection(sel);
  if (!resolved || !sel) return null;
  return { ...resolved, rect: selectionRect(sel) };
}

/**
 * Track the document text selection and expose the resolved fragment. Re-reads
 * on `mouseup`, on a debounced `selectionchange` (keyboard Shift+arrow
 * selections), and clears on any scroll (capture phase) so the floating toolbar
 * never strands over content that moved.
 */
export function useTextSelection(): UseTextSelection {
  const [selection, setSelection] = useState<TextSelection | null>(null);

  const clear = useCallback(() => {
    const sel = window.getSelection();
    if (sel) sel.removeAllRanges();
    setSelection(null);
  }, []);

  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const onMouseUp = (): void => setSelection(readActiveSelection());

    // Keyboard selections (Shift+arrows) never fire mouseup — debounce the noisy
    // selectionchange so a settled keyboard selection surfaces the toolbar.
    const onSelectionChange = (): void => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
      debounceRef.current = setTimeout(() => {
        setSelection(readActiveSelection());
      }, SELECTION_DEBOUNCE_MS);
    };

    // A scroll anywhere (capture phase — scroll doesn't bubble) drops the
    // toolbar rather than leaving it floating over moved content.
    const onScroll = (): void => setSelection(null);

    document.addEventListener('mouseup', onMouseUp);
    document.addEventListener('selectionchange', onSelectionChange);
    document.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('mouseup', onMouseUp);
      document.removeEventListener('selectionchange', onSelectionChange);
      document.removeEventListener('scroll', onScroll, true);
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, []);

  return { selection, clear };
}
