import { describe, it, expect } from 'vitest';

import {
  MAX_QUOTES,
  MAX_QUOTE_CHARS,
  addQuote,
  docLabel,
  removeSentQuotes,
  sameQuote,
  snippet,
  type Quote,
} from './quotes';

const ms = (over: Partial<Quote> = {}): Quote => ({
  doc: 'manuscript',
  blockId: 'ab12cd',
  text: 'the rain fell',
  ...over,
});

const letter = (over: Partial<Quote> = {}): Quote => ({
  doc: 'letter',
  blockId: null,
  pid: 'p3',
  text: 'this scene drags',
  ...over,
});

describe('sameQuote', () => {
  it('is true for identical doc+blockId+pid+text', () => {
    expect(sameQuote(ms(), ms())).toBe(true);
    expect(sameQuote(letter(), letter())).toBe(true);
  });
  it('is false when any of doc/blockId/pid/text differ', () => {
    expect(sameQuote(ms(), ms({ text: 'other' }))).toBe(false);
    expect(sameQuote(ms(), ms({ blockId: 'zz99' }))).toBe(false);
    expect(sameQuote(letter(), letter({ pid: 'p4' }))).toBe(false);
    expect(sameQuote(ms(), letter())).toBe(false);
  });
});

describe('addQuote', () => {
  it('appends a distinct quote', () => {
    const next = addQuote([], ms());
    expect(next).toHaveLength(1);
    expect(next[0]).toEqual(ms());
  });

  it('stacks quotes from different docs (manuscript + letter coexist)', () => {
    const next = addQuote(addQuote([], ms()), letter());
    expect(next.map((q) => q.doc)).toEqual(['manuscript', 'letter']);
  });

  it('does not add a duplicate (same doc+pid/blockId+text)', () => {
    const first = addQuote([], ms());
    const second = addQuote(first, ms());
    expect(second).toHaveLength(1);
    expect(second).toBe(first); // unchanged reference — refused
  });

  it(`truncates a quote at the ${MAX_QUOTE_CHARS}-char boundary (boundary stays, over truncates ≤cap incl. ellipsis)`, () => {
    // Exactly at the cap: kept verbatim, no ellipsis.
    const atCap = 'a'.repeat(MAX_QUOTE_CHARS);
    const keptAtCap = addQuote([], ms({ blockId: 'atcap', text: atCap }));
    expect(keptAtCap[0].text).toBe(atCap);
    expect(keptAtCap[0].text.length).toBe(MAX_QUOTE_CHARS);
    // One over the cap: truncated to ≤cap, INCLUDING the ellipsis character.
    const overCap = 'a'.repeat(MAX_QUOTE_CHARS + 1);
    const truncated = addQuote([], ms({ blockId: 'over', text: overCap }));
    expect(truncated[0].text.length).toBeLessThanOrEqual(MAX_QUOTE_CHARS);
    expect(truncated[0].text.endsWith('…')).toBe(true);
  });

  it(`silently refuses beyond the hard cap of ${MAX_QUOTES}`, () => {
    let quotes: Quote[] = [];
    for (let i = 0; i < MAX_QUOTES; i += 1) {
      quotes = addQuote(quotes, ms({ blockId: `b${i}`, text: `line ${i}` }));
    }
    expect(quotes).toHaveLength(MAX_QUOTES);
    const capped = addQuote(quotes, ms({ blockId: 'overflow', text: 'one too many' }));
    expect(capped).toHaveLength(MAX_QUOTES);
    expect(capped).toBe(quotes); // unchanged reference — refused at cap
  });
});

describe('removeSentQuotes', () => {
  it('clears only the sent quotes — a chip added during the in-flight post survives', () => {
    const sentA = ms({ blockId: 'a', text: 'sent A' });
    const addedMidFlight = letter({ pid: 'p9', text: 'added while posting' });
    // State when the post resolves: the sent chip is still there AND a new one
    // the writer added mid-flight. Only the sent one is cleared.
    const next = removeSentQuotes([sentA, addedMidFlight], [sentA]);
    expect(next).toEqual([addedMidFlight]);
  });

  it('is a no-op when nothing was sent', () => {
    const q = [ms()];
    expect(removeSentQuotes(q, [])).toBe(q);
  });
});

describe('snippet', () => {
  it('leaves short text untouched (no ellipsis)', () => {
    expect(snippet('short line')).toBe('short line');
  });
  it('truncates text longer than ~90 chars with an ellipsis', () => {
    const long = 'x'.repeat(200);
    const out = snippet(long);
    expect(out.length).toBeLessThanOrEqual(90);
    expect(out.endsWith('…')).toBe(true);
  });
});

describe('docLabel', () => {
  it('maps known docs to display labels', () => {
    expect(docLabel('manuscript')).toBe('Manuscript');
    expect(docLabel('letter')).toBe("Editor's Letter");
    expect(docLabel('canon')).toBe('Canon'); // GW3.6 UAT 13: "Canon Book" → "Canon"
  });
  it('falls back to a capitalized doc name for unknown docs', () => {
    expect(docLabel('scratch')).toBe('Scratch');
  });
});
