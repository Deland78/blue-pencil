import { describe, it, expect, afterEach, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import {
  buildFindRanges,
  useDomFind,
  highlightApiSupported,
  FIND_FALLBACK_CLASS,
  FIND_HIGHLIGHT,
  FIND_HIGHLIGHT_CURRENT,
} from './useDomFind';

const opts = { caseSensitive: false, wholeWord: false };

/** A container whose children are the given (tag, text) pairs — no innerHTML. */
function makeContainer(children: Array<{ tag: string; text: string }>): HTMLElement {
  const el = document.createElement('div');
  for (const c of children) {
    const node = document.createElement(c.tag);
    node.append(document.createTextNode(c.text));
    el.append(node);
  }
  document.body.append(el);
  return el;
}

/** A container with mixed text + inline element nodes (a match spanning them). */
function makeMixedContainer(): HTMLElement {
  const el = document.createElement('div');
  el.append(document.createTextNode('ca'));
  const b = document.createElement('b');
  b.append(document.createTextNode('t'));
  el.append(b);
  el.append(document.createTextNode(' sat'));
  document.body.append(el);
  return el;
}

afterEach(() => {
  document.body.replaceChildren();
  delete (globalThis as Record<string, unknown>).Highlight;
  const css = (globalThis as { CSS?: { highlights?: unknown } }).CSS;
  if (css && 'highlights' in css) delete (css as { highlights?: unknown }).highlights;
});

describe('buildFindRanges (range math)', () => {
  it('finds matches and reports the uncapped total', () => {
    const el = makeContainer([{ tag: 'p', text: 'the cat sat on the cat mat' }]);
    const { ranges, total } = buildFindRanges(el, 'cat', opts);
    expect(total).toBe(2);
    expect(ranges).toHaveLength(2);
    expect(ranges[0].toString()).toBe('cat');
    expect(ranges[1].toString()).toBe('cat');
  });

  it('builds a range that spans inline-element boundaries', () => {
    const el = makeMixedContainer();
    const { ranges, total } = buildFindRanges(el, 'cat', opts);
    expect(total).toBe(1);
    expect(ranges[0].toString()).toBe('cat');
  });

  it('caps ranges but keeps the true total', () => {
    const el = makeContainer([{ tag: 'p', text: Array.from({ length: 305 }, () => 'x').join(' ') }]);
    const { ranges, total } = buildFindRanges(el, 'x', opts, 300);
    expect(total).toBe(305);
    expect(ranges).toHaveLength(300);
  });

  it('empty query yields nothing', () => {
    const el = makeContainer([{ tag: 'p', text: 'the cat' }]);
    expect(buildFindRanges(el, '', opts)).toEqual({ ranges: [], total: 0 });
  });
});

describe('buildFindRanges — block fusion guard (H2)', () => {
  it('two <p> blocks do NOT fuse into a cross-paragraph match', () => {
    const el = makeContainer([{ tag: 'p', text: 'end' }, { tag: 'p', text: 'game' }]);
    // Without the synthetic block separator this was a phantom "endgame".
    expect(buildFindRanges(el, 'endgame', opts).total).toBe(0);
  });

  it('a whole-word match at a block edge still matches', () => {
    const el = makeContainer([{ tag: 'p', text: 'end' }, { tag: 'p', text: 'game' }]);
    const { ranges, total } = buildFindRanges(el, 'end', { caseSensitive: false, wholeWord: true });
    expect(total).toBe(1);
    expect(ranges[0].toString()).toBe('end');
  });

  it('an inline element inside ONE block still fuses (cat across <b>)', () => {
    // "ca" + <b>t</b> + " sat" is one block — the match must still span it.
    const el = makeMixedContainer();
    expect(buildFindRanges(el, 'cat', opts).total).toBe(1);
  });

  it('a newline-only query reads as empty', () => {
    const el = makeContainer([{ tag: 'p', text: 'a' }, { tag: 'p', text: 'b' }]);
    expect(buildFindRanges(el, '\n', opts)).toEqual({ ranges: [], total: 0 });
  });
});

describe('useDomFind — fallback path (jsdom, no CSS.highlights)', () => {
  it('is unsupported under jsdom', () => {
    expect(highlightApiSupported()).toBe(false);
  });

  it('outlines the current match element and moves it on next', () => {
    const el = makeContainer([
      { tag: 'p', text: 'the cat' },
      { tag: 'p', text: 'the cat again' },
    ]);
    const ref = { current: el };
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});
    const { result } = renderHook(() => useDomFind(ref));
    expect(result.current.supported).toBe(false);

    const c = result.current.setQuery('cat', opts);
    expect(c).toEqual({ current: 1, total: 2, capped: false });
    const outlined = el.querySelectorAll(`.${FIND_FALLBACK_CLASS}`);
    expect(outlined).toHaveLength(1);
    expect(outlined[0]).toBe(el.querySelectorAll('p')[0]);

    result.current.next();
    const outlined2 = el.querySelectorAll(`.${FIND_FALLBACK_CLASS}`);
    expect(outlined2).toHaveLength(1);
    expect(outlined2[0]).toBe(el.querySelectorAll('p')[1]);

    result.current.clear();
    expect(el.querySelectorAll(`.${FIND_FALLBACK_CLASS}`)).toHaveLength(0);
    expect(scrollSpy).toHaveBeenCalled();
  });

  it('returns a zeroed count with no matches and never mutates nodes', () => {
    const el = makeContainer([{ tag: 'p', text: 'the cat' }]);
    const ref = { current: el };
    const childCountBefore = el.childNodes.length;
    const { result } = renderHook(() => useDomFind(ref));
    const c = result.current.setQuery('zzz', opts);
    expect(c).toEqual({ current: 0, total: 0, capped: false });
    // No <mark> wrapping — the node graph is unchanged.
    expect(el.childNodes.length).toBe(childCountBefore);
    expect(el.querySelector('mark')).toBeNull();
  });

  it('K2: preserveIndex keeps the active match; skipScroll suppresses the viewport yank', () => {
    const el = makeContainer([
      { tag: 'p', text: 'the cat' },
      { tag: 'p', text: 'the cat again' },
    ]);
    const ref = { current: el };
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});
    const { result } = renderHook(() => useDomFind(ref));
    result.current.setQuery('cat', opts); // index 0 → "1 of 2"
    result.current.next(); // index 1 → "2 of 2"
    scrollSpy.mockClear();

    // A background re-apply (the K2 conversation-search re-index): keep the match
    // and don't scroll.
    const c = result.current.setQuery('cat', opts, { preserveIndex: true, skipScroll: true });
    expect(c.current).toBe(2); // stayed on the 2nd match, not reset to 1
    expect(scrollSpy).not.toHaveBeenCalled();

    // Default (no applyOpts) still resets to the first match, today's behavior.
    const d = result.current.setQuery('cat', opts);
    expect(d.current).toBe(1);
  });
});

describe('useDomFind — per-instance highlight names (K7)', () => {
  it('a custom highlightName drives distinct registry entries (no clobber)', () => {
    const highlights = new Map<string, unknown>();
    (globalThis as { CSS?: unknown }).CSS = { highlights };
    class FakeHighlight {
      ranges: Range[];
      constructor(...ranges: Range[]) {
        this.ranges = ranges;
      }
    }
    (globalThis as Record<string, unknown>).Highlight = FakeHighlight;
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});

    const el = makeContainer([{ tag: 'p', text: 'the cat' }]);
    const ref = { current: el };
    const { result } = renderHook(() => useDomFind(ref, { highlightName: 'bp-find-galley' }));
    result.current.setQuery('cat', opts);

    expect(highlights.has('bp-find-galley')).toBe(true);
    expect(highlights.has('bp-find-galley-current')).toBe(true);
    // The DEFAULT names stay untouched, so a second (table) instance can't be
    // clobbered by this one.
    expect(highlights.has(FIND_HIGHLIGHT)).toBe(false);
    expect(highlights.has(FIND_HIGHLIGHT_CURRENT)).toBe(false);

    result.current.clear();
    expect(highlights.has('bp-find-galley')).toBe(false);
    expect(highlights.has('bp-find-galley-current')).toBe(false);
  });
});

describe('useDomFind — happy path (stubbed CSS Highlight API)', () => {
  it('registers overlay highlights without touching the DOM', () => {
    const highlights = new Map<string, unknown>();
    (globalThis as { CSS?: unknown }).CSS = { highlights };
    class FakeHighlight {
      ranges: Range[];
      constructor(...ranges: Range[]) {
        this.ranges = ranges;
      }
    }
    (globalThis as Record<string, unknown>).Highlight = FakeHighlight;
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});

    const el = makeContainer([
      { tag: 'p', text: 'the cat' },
      { tag: 'p', text: 'the cat' },
    ]);
    const childCountBefore = el.childNodes.length;
    const ref = { current: el };
    const { result } = renderHook(() => useDomFind(ref));
    expect(result.current.supported).toBe(true);

    result.current.setQuery('cat', opts);
    const all = highlights.get(FIND_HIGHLIGHT) as FakeHighlight;
    const current = highlights.get(FIND_HIGHLIGHT_CURRENT) as FakeHighlight;
    expect(all.ranges).toHaveLength(2);
    expect(current.ranges).toHaveLength(1);
    expect(el.childNodes.length).toBe(childCountBefore); // overlay only

    result.current.clear();
    expect(highlights.has(FIND_HIGHLIGHT)).toBe(false);
    expect(highlights.has(FIND_HIGHLIGHT_CURRENT)).toBe(false);
  });
});
