import { describe, it, expect } from 'vitest';

import { SLIP_KIND_REGISTRY, SLIP_KINDS, type SlipKind } from './slipKinds';

const EXPECTED_KINDS: SlipKind[] = ['proposal', 'append_proposal', 'fact', 'anchor', 'letter', 'riff_pitch', 'continuity'];
const DESCRIPTOR_FIELDS = ['tag', 'draftingLabel', 'delegated', 'terminalState', 'receiptCopy', 'renderBody', 'actions'];

describe('slipKinds — per-kind descriptor registry', () => {
  it('registers exactly the slip kinds (incl. the Phase-4 riff_pitch + GW3.4 continuity)', () => {
    expect(Object.keys(SLIP_KIND_REGISTRY).sort()).toEqual([...EXPECTED_KINDS].sort());
  });

  it('exposes the continuity descriptor: delegated, read-only, "Continuity" tag, never streams', () => {
    const d = SLIP_KIND_REGISTRY.continuity;
    expect(d.tag).toBe('Continuity');
    expect(d.delegated).toBe(true);
    expect(d.draftingLabel).toBeUndefined(); // posted whole — never streams
    expect(d.terminalState({ outcome: 'clean' })).toBeNull();
    expect(d.actions({} as never)).toBeNull(); // no decision buttons
    expect(d.receiptCopy('applied').lead).toBe(''); // delegated — no borrowed copy
  });

  it('exposes the riff_pitch descriptor with a "Pitch" tag', () => {
    expect(SLIP_KIND_REGISTRY.riff_pitch.tag).toBe('Pitch');
    // It delegates its whole card, so — like letter — its terminalState is inert.
    expect(SLIP_KIND_REGISTRY.riff_pitch.terminalState({ state: 'taken' })).toBeNull();
  });

  it('M: marks the delegated kinds (letter, riff_pitch, continuity) and only those', () => {
    expect(SLIP_KIND_REGISTRY.letter.delegated).toBe(true);
    expect(SLIP_KIND_REGISTRY.riff_pitch.delegated).toBe(true);
    expect(SLIP_KIND_REGISTRY.continuity.delegated).toBe(true);
    for (const kind of ['proposal', 'append_proposal', 'fact', 'anchor'] as SlipKind[]) {
      expect(SLIP_KIND_REGISTRY[kind].delegated).toBe(false);
    }
  });

  it('M: a delegated descriptor no longer LIES with borrowed receipt copy (riff_pitch returned PROPOSAL copy)', () => {
    // The pitch card renders its own receipt, so this is inert — and must not
    // claim "Applied to the manuscript" etc. It is honestly empty now.
    const rp = SLIP_KIND_REGISTRY.riff_pitch.receiptCopy('applied', 'x');
    expect(rp.lead).toBe('');
    expect(rp.glyph).toBe('');
    const lt = SLIP_KIND_REGISTRY.letter.receiptCopy('applied');
    expect(lt.lead).toBe('');
    // a real (non-delegated) kind still carries honest receipt copy
    expect(SLIP_KIND_REGISTRY.proposal.receiptCopy('applied').lead).toMatch(/applied/i);
  });

  it.each(EXPECTED_KINDS)('%s exposes every descriptor field', (kind) => {
    const descriptor = SLIP_KIND_REGISTRY[kind];
    for (const field of DESCRIPTOR_FIELDS) {
      expect(descriptor).toHaveProperty(field);
    }
    expect(typeof descriptor.tag).toBe('string');
    expect(typeof descriptor.delegated).toBe('boolean');
    expect(typeof descriptor.terminalState).toBe('function');
    expect(typeof descriptor.receiptCopy).toBe('function');
    expect(typeof descriptor.renderBody).toBe('function');
    expect(typeof descriptor.actions).toBe('function');
  });

  it('SLIP_KINDS set equals the registry keys', () => {
    expect([...SLIP_KINDS].sort()).toEqual([...EXPECTED_KINDS].sort());
    expect(SLIP_KINDS.size).toBe(Object.keys(SLIP_KIND_REGISTRY).length);
  });
});
