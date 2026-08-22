import { describe, it, expect, vi } from 'vitest';

import {
  verbsFor,
  CURRENT_PHASE,
  BRING_TO_TABLE,
  WHY_FLAGGED,
  TIGHTEN,
  WHY_NOTE,
  CHECK_CANON,
  SHOW_FIX,
  CONTINUE_HERE,
  KICK_IT_AROUND,
  PULL_FACTS,
  COMMIT_SECTION,
  type VerbContext,
} from './verbs';
import type { TextSelection } from './useTextSelection';

const RECT = {
  top: 0, left: 0, width: 0, height: 0, right: 0, bottom: 0, x: 0, y: 0, toJSON: () => ({}),
} as DOMRect;

const sel = (over: Partial<TextSelection> = {}): TextSelection => ({
  doc: 'manuscript',
  blockId: 'b1',
  text: 'the kill switch under the desk',
  rect: RECT,
  ...over,
});

/** A fully-wired verb context, with every callback a spy. */
function mkCtx(): VerbContext & {
  bringToTable: ReturnType<typeof vi.fn>;
  prefillComposer: ReturnType<typeof vi.fn>;
  postStructured: ReturnType<typeof vi.fn>;
  pullFacts: ReturnType<typeof vi.fn>;
  commitSection: ReturnType<typeof vi.fn>;
} {
  return {
    bringToTable: vi.fn(),
    prefillComposer: vi.fn(),
    postStructured: vi.fn(),
    pullFacts: vi.fn(),
    commitSection: vi.fn(),
  };
}

describe('verbs — Phase 3 registry', () => {
  it('CURRENT_PHASE is 6', () => {
    expect(CURRENT_PHASE).toBe(6);
  });

  it('verbsFor("manuscript", 3) includes the phase-3 structured verbs + the phase-2 verbs + Bring', () => {
    const ids = verbsFor('manuscript', 3).map((v) => v.id);
    expect(ids).toContain('bring-to-table');
    expect(ids).toContain('why-flagged');
    expect(ids).toContain('tighten');
    expect(ids).toContain('show-fix');
    expect(ids).toContain('continue-here');
    expect(ids).toContain('check-canon');
    expect(ids).not.toContain('why-note');
  });

  it('the phase-3 structured verbs are EXCLUDED at phase 2 (no dead controls before their phase)', () => {
    const ids = verbsFor('manuscript', 2).map((v) => v.id);
    expect(ids).toContain('tighten');
    for (const id of ['show-fix', 'continue-here', 'check-canon']) {
      expect(ids).not.toContain(id);
    }
  });

  it('verbsFor("letter", 3) still offers only Why? (why-note) + Bring, not the manuscript verbs', () => {
    const ids = verbsFor('letter', 3).map((v) => v.id);
    expect(ids).toContain('why-note');
    expect(ids).toContain('bring-to-table');
    for (const id of ['show-fix', 'continue-here', 'check-canon', 'tighten', 'why-flagged']) {
      expect(ids).not.toContain(id);
    }
  });

  it('verbsFor(x, 1) excludes every later-phase verb (only Bring survives)', () => {
    for (const doc of ['manuscript', 'letter', 'concept', 'canon', 'continuity']) {
      expect(verbsFor(doc, 1).map((v) => v.id)).toEqual(['bring-to-table']);
    }
  });

  it('BRING_TO_TABLE still bypasses the composer (no addressed/template)', () => {
    expect(BRING_TO_TABLE.addressed).toBeUndefined();
    expect(BRING_TO_TABLE.template).toBeUndefined();
  });
});

describe('verbs — ask-the-room (unchanged prose verbs)', () => {
  it("an ask-verb's run brings the selection as a quote chip AND prefills a SHORT question (never inlines the prose)", () => {
    const ctx = mkCtx();
    const s = sel({ text: 'the kill switch under the desk' });

    WHY_FLAGGED.run(s, ctx);
    expect(ctx.bringToTable).toHaveBeenCalledWith(s);
    expect(ctx.prefillComposer).toHaveBeenCalledTimes(1);
    const [passedSel, opts] = ctx.prefillComposer.mock.calls[0];
    expect(passedSel).toBe(s);
    expect(opts.addressed).toBe('editor');
    expect(opts.template).toBe('Why is this flagged?');
    expect(opts.template).not.toContain('the kill switch under the desk');

    WHY_NOTE.run(sel({ doc: 'letter', text: 'this scene drags' }), ctx);
    expect(ctx.prefillComposer.mock.calls[1][1].addressed).toBe('editor');
    expect(ctx.prefillComposer.mock.calls[1][1].template).toBe('Why this note?');

    CHECK_CANON.run(s, ctx);
    // Check canon is an ask to the EDITOR — prose, not a structured post.
    expect(ctx.prefillComposer.mock.calls[2][1].addressed).toBe('editor');
    expect(ctx.prefillComposer.mock.calls[2][1].template).toMatch(/canon/i);
    expect(ctx.postStructured).not.toHaveBeenCalled();
  });

  it('exposes ask-verb questions as `template` metadata (single source, no drift)', () => {
    expect(WHY_FLAGGED.template).toBe('Why is this flagged?');
    expect(TIGHTEN.template).toBe('Tighten this.');
    expect(WHY_NOTE.template).toBe('Why this note?');
    expect(CHECK_CANON.template).toMatch(/canon/i);
  });
});

describe('verbs — Phase 3 structured posts', () => {
  it('Show me the fix posts a { mode: "proposal" } request to the Writer (no composer prefill)', () => {
    const ctx = mkCtx();
    const s = sel();
    SHOW_FIX.run(s, ctx);
    expect(ctx.postStructured).toHaveBeenCalledTimes(1);
    const [passedSel, opts] = ctx.postStructured.mock.calls[0];
    expect(passedSel).toBe(s);
    expect(opts.mode).toBe('proposal');
    expect(opts.text).toMatch(/fix/i);
    expect(ctx.prefillComposer).not.toHaveBeenCalled();
  });

  it('Continue from here posts a { mode: "append" } request to the Writer', () => {
    const ctx = mkCtx();
    const s = sel();
    CONTINUE_HERE.run(s, ctx);
    expect(ctx.postStructured).toHaveBeenCalledWith(s, { mode: 'append', text: 'Continue from here.' });
    expect(ctx.prefillComposer).not.toHaveBeenCalled();
  });

  it('Tighten posts a proposal request to the Writer (its phase-2 prose branch is retired)', () => {
    const ctx = mkCtx();
    const s = sel();
    TIGHTEN.run(s, ctx);
    expect(ctx.postStructured).toHaveBeenCalledWith(s, { mode: 'proposal', text: 'Tighten this.' });
    expect(ctx.prefillComposer).not.toHaveBeenCalled();
    expect(ctx.bringToTable).not.toHaveBeenCalled();
  });
});

describe('verbs — Phase 4 riff ("Kick it around")', () => {
  it('verbsFor("manuscript", 4) includes Kick it around; phase 3 does NOT (no dead control)', () => {
    expect(verbsFor('manuscript', 4).map((v) => v.id)).toContain('kick-it-around');
    expect(verbsFor('manuscript', 3).map((v) => v.id)).not.toContain('kick-it-around');
  });

  it('is offered on concept spans too, but not on the read-only docs (letter/canon)', () => {
    expect(verbsFor('concept', 4).map((v) => v.id)).toContain('kick-it-around');
    expect(verbsFor('letter', 4).map((v) => v.id)).not.toContain('kick-it-around');
    expect(verbsFor('canon', 4).map((v) => v.id)).not.toContain('kick-it-around');
  });

  it('posts a { mode: "riff" } request via postStructured with the selection quote', () => {
    const ctx = mkCtx();
    const s = sel();
    KICK_IT_AROUND.run(s, ctx);
    expect(ctx.postStructured).toHaveBeenCalledTimes(1);
    const [passedSel, opts] = ctx.postStructured.mock.calls[0];
    expect(passedSel).toBe(s);
    expect(opts.mode).toBe('riff');
    // No composer round-trip and no synonym duplication (single verb).
    expect(ctx.prefillComposer).not.toHaveBeenCalled();
  });

  it('is the ONLY riff verb (the spec\'s "Riff on this" is the same entry — no duplicate)', () => {
    const riffish = verbsFor('manuscript', 4).filter((v) => /riff|kick/i.test(v.id + v.label));
    expect(riffish).toHaveLength(1);
    expect(riffish[0].id).toBe('kick-it-around');
  });
});

describe('verbs — Phase 6 pull-facts ("Pull facts")', () => {
  it('verbsFor("manuscript", 6) and verbsFor("concept", 6) both include pull-facts', () => {
    expect(verbsFor('manuscript', CURRENT_PHASE).map((v) => v.id)).toContain('pull-facts');
    expect(verbsFor('concept', CURRENT_PHASE).map((v) => v.id)).toContain('pull-facts');
  });

  it('is NOT offered on the read-only docs (letter / canon)', () => {
    expect(verbsFor('letter', CURRENT_PHASE).map((v) => v.id)).not.toContain('pull-facts');
    expect(verbsFor('canon', CURRENT_PHASE).map((v) => v.id)).not.toContain('pull-facts');
  });

  it('does NOT render before phase 6 (no dead control at phase 5)', () => {
    expect(verbsFor('manuscript', 5).map((v) => v.id)).not.toContain('pull-facts');
    expect(verbsFor('concept', 5).map((v) => v.id)).not.toContain('pull-facts');
  });

  it('run calls ctx.pullFacts with the selection and touches nothing else', () => {
    const ctx = mkCtx();
    const s = sel();
    PULL_FACTS.run(s, ctx);
    expect(ctx.pullFacts).toHaveBeenCalledTimes(1);
    expect(ctx.pullFacts).toHaveBeenCalledWith(s);
    expect(ctx.bringToTable).not.toHaveBeenCalled();
    expect(ctx.postStructured).not.toHaveBeenCalled();
    expect(ctx.prefillComposer).not.toHaveBeenCalled();
  });

  it('is non-primary (never touches the quote tray, so no at-cap disabled state)', () => {
    expect(PULL_FACTS.primary).toBeUndefined();
  });
});

describe('verbs — Phase 6 commit-section ("Commit section to canon")', () => {
  it('run calls ctx.commitSection with the selection and touches nothing else', () => {
    const ctx = mkCtx();
    const s = sel({ doc: 'concept', blockId: null, pid: 'c1', text: 'A city that forgets its dead.' });
    COMMIT_SECTION.run(s, ctx);
    expect(ctx.commitSection).toHaveBeenCalledTimes(1);
    expect(ctx.commitSection).toHaveBeenCalledWith(s);
    expect(ctx.pullFacts).not.toHaveBeenCalled();
    expect(ctx.bringToTable).not.toHaveBeenCalled();
    expect(ctx.postStructured).not.toHaveBeenCalled();
    expect(ctx.prefillComposer).not.toHaveBeenCalled();
  });

  it('is non-primary and carries no composer metadata (a direct-action verb)', () => {
    expect(COMMIT_SECTION.primary).toBeUndefined();
    expect(COMMIT_SECTION.addressed).toBeUndefined();
    expect(COMMIT_SECTION.template).toBeUndefined();
    expect(COMMIT_SECTION.label).toBe('Commit section to canon');
  });

  it('verbsFor("concept", 6) includes commit-section; it is NOT on any other doc', () => {
    expect(verbsFor('concept', CURRENT_PHASE).map((v) => v.id)).toContain('commit-section');
    for (const doc of ['manuscript', 'letter', 'canon', 'continuity']) {
      expect(
        verbsFor(doc, CURRENT_PHASE).map((v) => v.id),
        `${doc} must not offer commit-section`,
      ).not.toContain('commit-section');
    }
  });

  it('does NOT render before phase 6 (no dead control at phase 5)', () => {
    expect(verbsFor('concept', 5).map((v) => v.id)).not.toContain('commit-section');
  });

  it('§5.3/§9 pin: the concept verb set at CURRENT_PHASE is exactly this, in registry order', () => {
    // A regression net for the whole concept toolbar: Bring (always-on) → Kick it
    // around (P4) → Pull facts (P6) → Commit section (GW3.3), in registry order.
    expect(verbsFor('concept', CURRENT_PHASE).map((v) => v.id)).toEqual([
      'bring-to-table',
      'kick-it-around',
      'pull-facts',
      'commit-section',
    ]);
  });
});
