import { describe, it, expect } from 'vitest';
import { findMatches, wrapIndex, toSearchCount, escapeRegExp } from './findMatches';

const opts = (over: Partial<{ caseSensitive: boolean; wholeWord: boolean }> = {}) => ({
  caseSensitive: false,
  wholeWord: false,
  ...over,
});

describe('findMatches', () => {
  it('empty query yields zero matches', () => {
    expect(findMatches('the quick brown fox', '', opts())).toEqual([]);
  });

  it('empty text yields zero matches', () => {
    expect(findMatches('', 'fox', opts())).toEqual([]);
  });

  it('finds every occurrence in order', () => {
    const m = findMatches('a cat and a cat', 'cat', opts());
    expect(m).toEqual([
      { start: 2, end: 5 },
      { start: 12, end: 15 },
    ]);
  });

  it('is case-insensitive by default', () => {
    const m = findMatches('The THE the', 'the', opts());
    expect(m).toHaveLength(3);
    // Spans are into the ORIGINAL text.
    expect(m[0]).toEqual({ start: 0, end: 3 });
  });

  it('is case-sensitive when asked', () => {
    const m = findMatches('The THE the', 'the', opts({ caseSensitive: true }));
    expect(m).toEqual([{ start: 8, end: 11 }]);
  });

  it('whole-word gates on word boundaries', () => {
    const m = findMatches('cat cats scatter cat.', 'cat', opts({ wholeWord: true }));
    // "cat" (0), the "cat" inside "cats"/"scatter" rejected, "cat" before "." (17) kept.
    expect(m).toEqual([
      { start: 0, end: 3 },
      { start: 17, end: 20 },
    ]);
  });

  it('whole-word still finds a valid match immediately after a rejected one', () => {
    // "in" inside "inn" is rejected, but the standalone "in" must still be found.
    const m = findMatches('inn in', 'in', opts({ wholeWord: true }));
    expect(m).toEqual([{ start: 4, end: 6 }]);
  });

  it('matches never overlap', () => {
    const m = findMatches('aaaa', 'aa', opts());
    expect(m).toEqual([
      { start: 0, end: 2 },
      { start: 2, end: 4 },
    ]);
  });

  it('handles accented word chars in boundary tests', () => {
    // café is one word; "caf" is not whole-word because 'é' is a word char.
    const m = findMatches('café', 'caf', opts({ wholeWord: true }));
    expect(m).toEqual([]);
  });

  it('H1: a length-changing case-fold char never drifts later offsets', () => {
    // 'İ'.toLowerCase() is TWO code units — the old toLowerCase() scan indexed a
    // longer haystack, shifting every offset after it. The span must point into
    // the ORIGINAL string: "word" begins at 9.
    const m = findMatches('İstanbul word', 'word', opts());
    expect(m).toEqual([{ start: 9, end: 13 }]);
    // And the reported span really is the word (offsets are honest).
    expect('İstanbul word'.slice(m[0].start, m[0].end)).toBe('word');
  });

  it('H1: simple case folding — "i" no longer matches "İ" (standard find-bar)', () => {
    // Documented semantics change: regex `i` is simple folding, so an ASCII "i"
    // query does not match the dotted capital İ.
    expect(findMatches('İ', 'i', opts())).toEqual([]);
  });

  it('treats regex metacharacters in the query as literals', () => {
    expect(findMatches('a.b a.b axb', 'a.b', opts())).toEqual([
      { start: 0, end: 3 },
      { start: 4, end: 7 },
    ]);
  });
});

describe('escapeRegExp', () => {
  it('escapes every RegExp metacharacter', () => {
    expect(new RegExp(escapeRegExp('a.(b)*')).test('a.(b)*')).toBe(true);
    expect(new RegExp(escapeRegExp('a.b')).test('axb')).toBe(false);
  });
});

describe('wrapIndex', () => {
  it('wraps forward and backward within [0, len)', () => {
    expect(wrapIndex(0, 1, 3)).toBe(1);
    expect(wrapIndex(2, 1, 3)).toBe(0); // wraps to start
    expect(wrapIndex(0, -1, 3)).toBe(2); // wraps to end
  });
  it('returns -1 for an empty set', () => {
    expect(wrapIndex(-1, 1, 0)).toBe(-1);
  });
});

describe('toSearchCount', () => {
  it('is 1-based, zero at index -1, and capped when total > shown', () => {
    expect(toSearchCount(-1, 0, 0)).toEqual({ current: 0, total: 0, capped: false });
    expect(toSearchCount(0, 5, 5)).toEqual({ current: 1, total: 5, capped: false });
    expect(toSearchCount(2, 305, 300)).toEqual({ current: 3, total: 305, capped: true });
  });
});
