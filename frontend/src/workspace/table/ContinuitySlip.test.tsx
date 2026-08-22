/**
 * ContinuitySlip (GW 3.4 canon crosscheck, Task 7) — the crosscheck result as a
 * read-only paper slip on the desk. Renders straight from the turn payload (no
 * fetch), mirroring the galley ContinuityDoc's section structure. CVD-safe: the
 * sections are WORD-labeled (Conflicts / Your call), hue only a redundant second
 * signal. No decision buttons — a crosscheck is delivered, not decided.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';

import { ContinuitySlip } from './ContinuitySlip';
import type {
  ContinuityFlag,
  ContinuityOutcome,
  ContinuityReport,
  ContinuityTurnPayload,
  TableTurn,
} from '../api';

function flag(overrides: Partial<ContinuityFlag> = {}): ContinuityFlag {
  return {
    fact_id: 'f5',
    fact_text: 'Mina has a daughter in Vancouver.',
    draft_quote: 'Mina, who never had children, smiled.',
    explanation: 'The draft says Mina is childless, but canon gives her a daughter.',
    severity: 'high',
    ...overrides,
  };
}

function report(overrides: Partial<ContinuityReport> = {}): ContinuityReport {
  return { facts_checked: 1, flags: [], repairs_applied: [], ambiguous: [], ...overrides };
}

function turn(
  outcome: ContinuityOutcome,
  rep: ContinuityReport,
  text: string,
  factText = 'Mina has a daughter in Vancouver.',
): TableTurn {
  const payload: ContinuityTurnPayload = { fact_id: 'f5', fact_text: factText, outcome, report: rep };
  return {
    id: 't1',
    project_id: 'p1',
    seq: 9,
    speaker: 'system',
    kind: 'continuity',
    text,
    quotes: [],
    addressed: null,
    payload: payload as unknown as Record<string, unknown>,
  };
}

afterEach(cleanup);

describe('ContinuitySlip', () => {
  it('conflicts: renders each flag under word-labeled Conflicts + Your call sections, read-only', () => {
    const rep = report({
      facts_checked: 1,
      flags: [flag()],
      ambiguous: [
        flag({
          fact_id: 'f5',
          explanation: 'Ambiguous — the timeline could support either reading.',
          draft_quote: 'years before the relay',
        }),
      ],
    });
    render(<ContinuitySlip turn={turn('conflicts', rep, 'Crosscheck found a conflict.')} projectId="p1" />);

    // Word labels present (CVD-safe — meaning never rides on hue alone).
    expect(screen.getByText(/^conflicts$/i)).toBeInTheDocument();
    expect(screen.getByText(/your call/i)).toBeInTheDocument();

    // Per-flag: explanation + canon fact + draft quote.
    expect(screen.getByText(/draft says Mina is childless/i)).toBeInTheDocument();
    expect(screen.getByText(/timeline could support either reading/i)).toBeInTheDocument();
    expect(screen.getAllByText(/canon:/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/daughter in Vancouver/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/draft:/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/Mina, who never had children/i)).toBeInTheDocument();

    // Read-only — no decision buttons anywhere.
    expect(screen.queryByRole('button', { name: /accept|approve|decline|reject|retire/i })).toBeNull();
  });

  it('conflicts with ONLY ambiguous flags: the head reads "your call", never "conflict found"', () => {
    const rep = report({
      facts_checked: 1,
      flags: [],
      ambiguous: [flag({ explanation: 'The timeline could support either reading.' })],
    });
    const { container } = render(
      <ContinuitySlip turn={turn('conflicts', rep, 'x')} projectId="p1" />,
    );
    // The head sub reflects the ACTUAL content — an ambiguity is "your call", not
    // the overstated "conflict found".
    expect(container.querySelector('.bp-slip-sub')?.textContent).toMatch(/your call/i);
    expect(screen.queryByText(/conflict found/i)).toBeNull();
    // The Your-call section renders; the Conflicts section does not (flags empty).
    expect(screen.getAllByText(/your call/i).length).toBeGreaterThan(0);
    expect(screen.queryByText(/^conflicts$/i)).toBeNull();
  });

  it('renders EVERY flag when one fact is contradicted in multiple passages (unique keys)', () => {
    // A crosscheck scopes to ONE fact, so all flags share its fact_id — the keys
    // must still be unique or React drops/merges the second row.
    const rep = report({
      facts_checked: 1,
      flags: [
        flag({ fact_id: 'f5', explanation: 'First contradiction passage.' }),
        flag({ fact_id: 'f5', explanation: 'Second contradiction passage.' }),
      ],
    });
    render(<ContinuitySlip turn={turn('conflicts', rep, 'x')} projectId="p1" />);
    expect(screen.getByText(/first contradiction passage/i)).toBeInTheDocument();
    expect(screen.getByText(/second contradiction passage/i)).toBeInTheDocument();
  });

  it('clean: renders a clean receipt line, no conflict sections, no buttons', () => {
    render(
      <ContinuitySlip
        turn={turn('clean', report({ facts_checked: 1 }), 'Crosschecked — no conflicts.')}
        projectId="p1"
      />,
    );
    expect(screen.getByTestId('bp-continuity-slip-clean')).toHaveTextContent(/holds against the story|no contradiction/i);
    expect(screen.queryByText(/^conflicts$/i)).toBeNull();
    expect(screen.queryByRole('button', { name: /accept|approve|decline|reject/i })).toBeNull();
  });

  it('skipped_short: renders the not-enough-story copy', () => {
    render(
      <ContinuitySlip
        turn={turn('skipped_short', report({ facts_checked: 0 }), 'Not enough story to check yet.')}
        projectId="p1"
      />,
    );
    expect(screen.getByTestId('bp-continuity-slip-skipped')).toHaveTextContent(/not enough story/i);
  });

  it('skipped_gone: renders the fact-left-canon copy', () => {
    render(
      <ContinuitySlip
        turn={turn('skipped_gone', report({ facts_checked: 0 }), 'That fact is no longer in canon.')}
        projectId="p1"
      />,
    );
    expect(screen.getByTestId('bp-continuity-slip-skipped')).toHaveTextContent(/no longer in canon/i);
  });

  it('names the checked fact in the slip head area', () => {
    render(
      <ContinuitySlip
        turn={turn('clean', report({ facts_checked: 1 }), 'Crosschecked — no conflicts.', 'The relay collapses in 72 hours.')}
        projectId="p1"
      />,
    );
    expect(screen.getByTestId('bp-slip-continuity')).toHaveTextContent(/72 hours/i);
    // The "Continuity" tag marks it as a continuity slip.
    expect(screen.getByText(/^continuity$/i)).toBeInTheDocument();
  });

  it('when onGotoCite is wired, a flag can jump to the fact in the canon book', () => {
    const onGotoCite = vi.fn();
    const rep = report({ flags: [flag({ fact_id: 'f5' })] });
    render(
      <ContinuitySlip turn={turn('conflicts', rep, 'conflict')} projectId="p1" onGotoCite={onGotoCite} />,
    );
    fireEvent.click(screen.getByRole('button', { name: /find this fact in the canon book/i }));
    expect(onGotoCite).toHaveBeenCalledWith('canon', 'f5');
  });
});
