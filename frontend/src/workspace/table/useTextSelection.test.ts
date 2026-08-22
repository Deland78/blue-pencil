import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderHook, act, fireEvent } from '@testing-library/react';

import { resolveSelection, useTextSelection } from './useTextSelection';

// ---------------------------------------------------------------------------
// A minimal Selection stand-in. jsdom's real Selection is too limited to drive
// programmatically, so we hand the hook exactly the surface it reads:
// isCollapsed, toString(), anchorNode, getRangeAt().getBoundingClientRect().
// ---------------------------------------------------------------------------
function fakeSelection(anchorNode: Node | null, text: string): Selection {
  return {
    isCollapsed: text.length === 0,
    anchorNode,
    toString: () => text,
    removeAllRanges: () => {},
    getRangeAt: () => ({
      getBoundingClientRect: () => ({
        top: 100,
        left: 50,
        width: 200,
        height: 18,
        right: 250,
        bottom: 118,
        x: 50,
        y: 100,
        toJSON: () => ({}),
      }),
    }),
  } as unknown as Selection;
}

/** Build `<tag attr=…>text</tag>` in a host div without touching innerHTML. */
function mountEl(
  tag: string,
  attrs: Record<string, string>,
  text: string,
): { host: HTMLElement; textNode: ChildNode } {
  const host = document.createElement('div');
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.textContent = text;
  host.appendChild(el);
  document.body.appendChild(host);
  return { host, textNode: el.firstChild! };
}

afterEach(() => {
  document.body.textContent = '';
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('resolveSelection', () => {
  it('resolves a galley [data-pid]/[data-doc] host to {doc, pid, text}', () => {
    const { textNode } = mountEl('div', { 'data-doc': 'letter', 'data-pid': 'p3' }, 'this scene drags a little');
    const out = resolveSelection(fakeSelection(textNode, 'scene drags'));
    expect(out).toEqual({ doc: 'letter', blockId: null, pid: 'p3', text: 'scene drags' });
  });

  it('resolves a manuscript block via the stamped data-block-id attribute', () => {
    const { textNode } = mountEl('p', { 'data-block-id': 'ab12cd', 'data-origin': 'writer' }, 'the rain fell hard');
    const out = resolveSelection(fakeSelection(textNode, 'rain fell'));
    expect(out).toEqual({ doc: 'manuscript', blockId: 'ab12cd', text: 'rain fell' });
  });

  it('returns null for a collapsed / empty selection', () => {
    const { textNode } = mountEl('p', { 'data-block-id': 'ab12cd' }, 'x');
    expect(resolveSelection(fakeSelection(textNode, ''))).toBeNull();
  });

  it('returns null for whitespace-only text', () => {
    const { textNode } = mountEl('p', { 'data-block-id': 'ab12cd' }, 'x');
    expect(resolveSelection(fakeSelection(textNode, '   \n'))).toBeNull();
  });

  it('returns null when the selection is outside any pid/manuscript host', () => {
    const { textNode } = mountEl('div', { class: 'chrome' }, 'just some UI text');
    expect(resolveSelection(fakeSelection(textNode, 'some UI'))).toBeNull();
  });

  it('returns null when there is no selection at all', () => {
    expect(resolveSelection(null)).toBeNull();
  });

  // -------------------------------------------------------------------------
  // GW3.3 §5.3 / §10 LOAD-BEARING IDENTITY PIN.
  //
  // Once the concept becomes a TipTap doc (PR 3b), its nodes carry BOTH
  // data-pid AND data-block-id (same value) + data-doc="concept" — stamped by
  // conceptExtensions (blocks.ts, PR 3a). hostFor MUST hit the [data-pid]
  // branch FIRST so a concept selection resolves to {doc:'concept',
  // blockId:null, pid} — the exact identity the Table's verbs/preamble/
  // extraction-tagging/gotoCite all key on. A regression in either
  // blocks.ts attr rendering OR this hostFor precedence breaks all of them at
  // once, silently. Any change to blocks.ts attribute rendering or to hostFor
  // MUST re-run this block.
  // -------------------------------------------------------------------------

  it('§5.3: a concept-TipTap node (data-pid + data-block-id + data-doc) resolves to the concept pid, not a manuscript block', () => {
    // A single concept paragraph as conceptExtensions renders it: data-pid ===
    // data-block-id, plus the constant data-doc="concept" and data-origin.
    const { textNode } = mountEl(
      'p',
      { 'data-pid': 'c7', 'data-block-id': 'c7', 'data-doc': 'concept', 'data-origin': 'writer' },
      'the harbor went quiet at dusk',
    );
    const out = resolveSelection(fakeSelection(textNode, 'harbor went quiet'));
    // pid branch wins even though data-block-id is ALSO present on the node.
    expect(out).toEqual({ doc: 'concept', blockId: null, pid: 'c7', text: 'harbor went quiet' });
  });

  it('§5.3: a manuscript node (data-block-id only, no data-pid) still resolves to a manuscript block', () => {
    // The manuscript is byte-unchanged: no data-pid, so hostFor falls through
    // to the [data-block-id] branch → {doc:'manuscript', blockId}.
    const { textNode } = mountEl('p', { 'data-block-id': 'ab12cd', 'data-origin': 'writer' }, 'the rain fell hard');
    const out = resolveSelection(fakeSelection(textNode, 'rain fell'));
    expect(out).toEqual({ doc: 'manuscript', blockId: 'ab12cd', text: 'rain fell' });
  });

  it('§5.3: a multi-block concept drag attributes to the ANCHOR concept node and clamps text to it', () => {
    // The native-selection clamp path (useTextSelection.ts) is now REACHABLE
    // for the concept (it was invisible when the concept was a textarea): a
    // drag from concept block c7 into c8 keeps only c7's portion, attributed to
    // c7 — the persisted quote never claims text from c8.
    const wrap = document.createElement('div');
    const p1 = document.createElement('p');
    p1.setAttribute('data-pid', 'c7');
    p1.setAttribute('data-block-id', 'c7');
    p1.setAttribute('data-doc', 'concept');
    p1.textContent = 'first paragraph text';
    const p2 = document.createElement('p');
    p2.setAttribute('data-pid', 'c8');
    p2.setAttribute('data-block-id', 'c8');
    p2.setAttribute('data-doc', 'concept');
    p2.textContent = 'second paragraph text';
    wrap.append(p1, p2);
    document.body.appendChild(wrap);

    const range = document.createRange();
    range.setStart(p1.firstChild!, 6); // start of "paragraph text" in c7
    range.setEnd(p2.firstChild!, 6); // into "second" in c8
    const sel = {
      isCollapsed: false,
      anchorNode: p1.firstChild,
      focusNode: p2.firstChild,
      rangeCount: 1,
      toString: () => range.toString(),
      getRangeAt: () => range,
      removeAllRanges: () => {},
    } as unknown as Selection;

    expect(resolveSelection(sel)).toEqual({
      doc: 'concept',
      blockId: null,
      pid: 'c7',
      text: 'paragraph text',
    });
  });

  it('attributes a multi-block drag to the ANCHOR block and clamps text to it', () => {
    // Two manuscript blocks; a drag from inside blkA into blkB.
    const wrap = document.createElement('div');
    const p1 = document.createElement('p');
    p1.setAttribute('data-block-id', 'blkA');
    p1.textContent = 'first paragraph text';
    const p2 = document.createElement('p');
    p2.setAttribute('data-block-id', 'blkB');
    p2.textContent = 'second paragraph text';
    wrap.append(p1, p2);
    document.body.appendChild(wrap);

    const range = document.createRange();
    range.setStart(p1.firstChild!, 6); // start of "paragraph text" in blkA
    range.setEnd(p2.firstChild!, 6); // into "second" in blkB
    const sel = {
      isCollapsed: false,
      anchorNode: p1.firstChild,
      focusNode: p2.firstChild,
      rangeCount: 1,
      toString: () => range.toString(),
      getRangeAt: () => range,
      removeAllRanges: () => {},
    } as unknown as Selection;

    // Only the anchor block's portion, attributed to the anchor block — the
    // quote never claims text from blkB.
    expect(resolveSelection(sel)).toEqual({
      doc: 'manuscript',
      blockId: 'blkA',
      text: 'paragraph text',
    });
  });
});

describe('useTextSelection', () => {
  it('exposes the resolved selection on mouseup and collapses on empty', () => {
    const { textNode } = mountEl('p', { 'data-block-id': 'ab12cd' }, 'the rain fell hard');

    const getSel = vi.spyOn(window, 'getSelection');
    getSel.mockReturnValue(fakeSelection(textNode, 'rain fell'));

    const { result } = renderHook(() => useTextSelection());
    expect(result.current.selection).toBeNull();

    act(() => {
      fireEvent.mouseUp(document);
    });
    expect(result.current.selection).not.toBeNull();
    expect(result.current.selection).toMatchObject({
      doc: 'manuscript',
      blockId: 'ab12cd',
      text: 'rain fell',
    });
    expect(result.current.selection!.rect).toBeDefined();

    // Now collapse: an empty selection hides (returns null).
    getSel.mockReturnValue(fakeSelection(textNode, ''));
    act(() => {
      fireEvent.mouseUp(document);
    });
    expect(result.current.selection).toBeNull();
  });

  it('dismisses the selection on scroll (the toolbar never strands over moved content)', () => {
    const { textNode } = mountEl('p', { 'data-block-id': 'blk1' }, 'the rain fell hard');
    vi.spyOn(window, 'getSelection').mockReturnValue(fakeSelection(textNode, 'rain fell'));

    const { result } = renderHook(() => useTextSelection());
    act(() => {
      fireEvent.mouseUp(document);
    });
    expect(result.current.selection).not.toBeNull();

    // A scroll anywhere (capture phase) clears it.
    act(() => {
      fireEvent.scroll(document);
    });
    expect(result.current.selection).toBeNull();
  });

  it('surfaces a keyboard selection via a debounced selectionchange (no mouseup)', () => {
    vi.useFakeTimers();
    const { textNode } = mountEl('p', { 'data-block-id': 'blk1' }, 'the rain fell hard');
    vi.spyOn(window, 'getSelection').mockReturnValue(fakeSelection(textNode, 'rain fell'));

    const { result } = renderHook(() => useTextSelection());
    act(() => {
      document.dispatchEvent(new Event('selectionchange'));
    });
    // Debounced — nothing until the window elapses.
    expect(result.current.selection).toBeNull();
    act(() => {
      vi.advanceTimersByTime(160);
    });
    expect(result.current.selection).toMatchObject({ blockId: 'blk1', text: 'rain fell' });
  });

  it('clear() drops the selection', () => {
    const { textNode } = mountEl('p', { 'data-block-id': 'ab12cd' }, 'the rain fell hard');
    vi.spyOn(window, 'getSelection').mockReturnValue(fakeSelection(textNode, 'rain fell'));

    const { result } = renderHook(() => useTextSelection());
    act(() => {
      fireEvent.mouseUp(document);
    });
    expect(result.current.selection).not.toBeNull();
    act(() => {
      result.current.clear();
    });
    expect(result.current.selection).toBeNull();
  });
});
