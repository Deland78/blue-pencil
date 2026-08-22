import { describe, it, expect } from 'vitest';
import { diffWords } from './diffWords';

describe('diffWords — word-level before/after diff', () => {
  it('isolates a single changed word, keeping the shared prefix/suffix', () => {
    const d = diffWords('the quick brown fox', 'the slow brown fox');
    expect(d.pre).toBe('the ');
    expect(d.del).toBe('quick');
    expect(d.add).toBe('slow');
    expect(d.suf).toBe(' brown fox');
  });

  it('reassembles losslessly — pre+del+suf === before, pre+add+suf === after', () => {
    const before = 'she reached for the switch under the desk';
    const after = 'she reached for the kill switch beneath the desk';
    const d = diffWords(before, after);
    expect(d.pre + d.del + d.suf).toBe(before);
    expect(d.pre + d.add + d.suf).toBe(after);
  });

  it('handles a pure insertion (only add, empty del)', () => {
    const d = diffWords('a quiet room', 'a very quiet room');
    expect(d.del).toBe('');
    expect(d.add).toContain('very');
    expect(d.pre + d.del + d.suf).toBe('a quiet room');
    expect(d.pre + d.add + d.suf).toBe('a very quiet room');
  });

  it('handles a pure deletion (only del, empty add)', () => {
    const d = diffWords('a very quiet room', 'a quiet room');
    expect(d.add).toBe('');
    expect(d.del).toContain('very');
    expect(d.pre + d.add + d.suf).toBe('a quiet room');
  });

  it('collapses a whole-string rewrite to del→add (no shared words)', () => {
    const d = diffWords('alpha beta', 'gamma delta');
    expect(d.pre).toBe('');
    expect(d.suf).toBe('');
    expect(d.del).toBe('alpha beta');
    expect(d.add).toBe('gamma delta');
  });

  it('identical strings yield empty del and add', () => {
    const d = diffWords('no change here', 'no change here');
    expect(d.del).toBe('');
    expect(d.add).toBe('');
    expect(d.pre + d.suf).toBe('no change here');
  });

  it('preserves internal whitespace exactly across the reassembly', () => {
    const before = 'one   two';
    const after = 'one   three';
    const d = diffWords(before, after);
    expect(d.pre + d.del + d.suf).toBe(before);
    expect(d.pre + d.add + d.suf).toBe(after);
  });
});
