import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { SelectionToolbar } from './SelectionToolbar';
import { verbsFor, VERB_RULES, BRING_TO_TABLE } from './verbs';
import type { TextSelection } from './useTextSelection';

const sel = (over: Partial<TextSelection> = {}): TextSelection => ({
  doc: 'manuscript',
  blockId: 'ab12cd',
  text: 'the rain fell',
  rect: {
    top: 100, left: 50, width: 200, height: 18,
    right: 250, bottom: 118, x: 50, y: 100, toJSON: () => ({}),
  } as DOMRect,
  ...over,
});

describe('verbsFor registry', () => {
  it('phase 1 returns exactly one primary "Bring to the table" verb for every doc', () => {
    for (const doc of ['manuscript', 'letter', 'concept', 'canon', 'continuity']) {
      const verbs = verbsFor(doc, 1);
      expect(verbs).toHaveLength(1);
      expect(verbs[0].id).toBe('bring-to-table');
      expect(verbs[0].label).toBe('Bring to the table');
      expect(verbs[0].primary).toBe(true);
    }
  });

  it('returns [] for a phase below the verb\'s minPhase (so the toolbar can refuse to render)', () => {
    expect(verbsFor('manuscript', 0)).toEqual([]);
  });

  it('exposes an extensible rule registry later phases can push onto', () => {
    expect(Array.isArray(VERB_RULES)).toBe(true);
    expect(VERB_RULES.some((r) => r.verb === BRING_TO_TABLE)).toBe(true);
  });
});

describe('SelectionToolbar', () => {
  it('renders nothing when there is no selection', () => {
    const { container } = render(
      <SelectionToolbar selection={null} onBringToTable={vi.fn()} />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('renders nothing when verbsFor returns [] (no dead controls)', () => {
    const { container } = render(
      <SelectionToolbar selection={sel()} phase={0} onBringToTable={vi.fn()} />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('renders the "Bring to the table" primary verb for an active selection', () => {
    render(<SelectionToolbar selection={sel()} onBringToTable={vi.fn()} />);
    expect(screen.getByRole('button', { name: /bring to the table/i })).toBeInTheDocument();
  });

  it('calls onBringToTable with the selection when the primary verb is clicked', () => {
    const onBring = vi.fn();
    const s = sel();
    render(<SelectionToolbar selection={s} onBringToTable={onBring} />);
    fireEvent.click(screen.getByRole('button', { name: /bring to the table/i }));
    expect(onBring).toHaveBeenCalledTimes(1);
    expect(onBring).toHaveBeenCalledWith(s);
  });

  it('positions itself as a fixed popover', () => {
    render(<SelectionToolbar selection={sel()} onBringToTable={vi.fn()} />);
    const toolbar = screen.getByRole('toolbar', { name: /selection actions/i });
    expect(toolbar).toHaveStyle({ position: 'fixed' });
  });

  it('disables the primary verb WITH a reason when the tray is at the cap (8 chips)', () => {
    const full = Array.from({ length: 8 }, (_, i) => ({
      doc: 'manuscript',
      blockId: `b${i}`,
      text: `q${i}`,
    }));
    const onBring = vi.fn();
    render(<SelectionToolbar selection={sel()} quotes={full} onBringToTable={onBring} />);
    const btn = screen.getByRole('button', { name: /tray is full — remove a chip/i });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', expect.stringMatching(/remove a chip/i));
    // A disabled control cannot fire its action — no silent no-op.
    fireEvent.click(btn);
    expect(onBring).not.toHaveBeenCalled();
  });

  it('a Phase-3 structured verb ("Show me the fix") routes to onPostStructured', () => {
    const onPostStructured = vi.fn();
    const s = sel();
    render(
      <SelectionToolbar
        selection={s}
        phase={3}
        onBringToTable={vi.fn()}
        onPostStructured={onPostStructured}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /show me the fix/i }));
    expect(onPostStructured).toHaveBeenCalledWith(s, { mode: 'proposal', text: 'Show me the fix.' });
  });

  it('J: offers "Continue from here" when the selection sits in the FINAL block', () => {
    const s = sel({ blockId: 'last' });
    render(
      <SelectionToolbar selection={s} phase={3} getLastBlockId={() => "last"} onBringToTable={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: /continue from here/i })).toBeInTheDocument();
  });

  it('J: HIDES "Continue from here" for a mid-document selection (append would misplace it)', () => {
    const s = sel({ blockId: 'middle' });
    render(
      <SelectionToolbar selection={s} phase={3} getLastBlockId={() => "last"} onBringToTable={vi.fn()} />,
    );
    expect(screen.queryByRole('button', { name: /continue from here/i })).toBeNull();
    // The other manuscript verbs still render — only Continue is gated.
    expect(screen.getByRole('button', { name: /show me the fix/i })).toBeInTheDocument();
  });

  it('J: leaves "Continue from here" ungated when the last block id is unknown', () => {
    const s = sel({ blockId: 'middle' });
    render(<SelectionToolbar selection={s} phase={3} onBringToTable={vi.fn()} />);
    // lastBlockId undefined → can't know → keep the verb (non-breaking default).
    expect(screen.getByRole('button', { name: /continue from here/i })).toBeInTheDocument();
  });

  it('a Phase-6 "Pull facts" verb on a concept selection routes to onPullFacts', () => {
    const onPullFacts = vi.fn();
    const s = sel({ doc: 'concept', blockId: null, pid: 'c1', text: 'A city that forgets its dead.' });
    // Render WITHOUT onRunVerb (which would intercept ALL verbs) so the verb's
    // own run → ctx.pullFacts path is exercised.
    render(
      <SelectionToolbar selection={s} onBringToTable={vi.fn()} onPullFacts={onPullFacts} />,
    );
    fireEvent.click(screen.getByRole('button', { name: /pull facts/i }));
    expect(onPullFacts).toHaveBeenCalledTimes(1);
    expect(onPullFacts).toHaveBeenCalledWith(s);
  });

  it('a GW3.3 "Commit section to canon" verb on a concept selection routes to onCommitSection', () => {
    const onCommitSection = vi.fn();
    const s = sel({ doc: 'concept', blockId: null, pid: 'c1', text: 'A city that forgets its dead.' });
    // Render WITHOUT onRunVerb so the verb's own run → ctx.commitSection path fires.
    render(
      <SelectionToolbar selection={s} onBringToTable={vi.fn()} onCommitSection={onCommitSection} />,
    );
    fireEvent.click(screen.getByRole('button', { name: /commit section to canon/i }));
    expect(onCommitSection).toHaveBeenCalledTimes(1);
    expect(onCommitSection).toHaveBeenCalledWith(s);
  });

  it('routes EVERY verb through onRunVerb when provided — the primary is not special-cased', () => {
    const onRunVerb = vi.fn();
    const onBring = vi.fn();
    const s = sel();
    render(
      <SelectionToolbar selection={s} onRunVerb={onRunVerb} onBringToTable={onBring} />,
    );
    fireEvent.click(screen.getByRole('button', { name: /bring to the table/i }));
    expect(onRunVerb).toHaveBeenCalledTimes(1);
    expect(onRunVerb).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'bring-to-table' }),
      s,
    );
    // Interception owns it — the default bring action is not also fired.
    expect(onBring).not.toHaveBeenCalled();
  });
});
