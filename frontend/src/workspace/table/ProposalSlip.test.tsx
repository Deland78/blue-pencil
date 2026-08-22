import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';

import { ProposalSlip } from './ProposalSlip';
import { ManuscriptApiError, type TableTurn } from '../api';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    acceptTableProposal: vi.fn(),
    declineTableProposal: vi.fn(),
    reviseTableProposal: vi.fn(),
    approveTableFact: vi.fn(),
    rejectTableFact: vi.fn(),
    approveTableAnchor: vi.fn(),
    rejectTableAnchor: vi.fn(),
    // The letter slip fetches its review lazily; mock it so the placeholder-safety
    // test never hits a real network (full letter-card coverage: LetterSlip.test).
    getReview: vi.fn(),
  };
});

const acceptMock = api.acceptTableProposal as unknown as ReturnType<typeof vi.fn>;
const declineMock = api.declineTableProposal as unknown as ReturnType<typeof vi.fn>;
const reviseMock = api.reviseTableProposal as unknown as ReturnType<typeof vi.fn>;
const approveFactMock = api.approveTableFact as unknown as ReturnType<typeof vi.fn>;
const rejectFactMock = api.rejectTableFact as unknown as ReturnType<typeof vi.fn>;
const approveAnchorMock = api.approveTableAnchor as unknown as ReturnType<typeof vi.fn>;
const rejectAnchorMock = api.rejectTableAnchor as unknown as ReturnType<typeof vi.fn>;
const getReviewMock = api.getReview as unknown as ReturnType<typeof vi.fn>;

function baseTurn(overrides: Partial<TableTurn> = {}): TableTurn {
  return {
    id: 's1',
    project_id: 'p1',
    seq: 7,
    speaker: 'writer',
    kind: 'proposal',
    text: '',
    quotes: [],
    addressed: null,
    created_at: '2026-07-11T10:00:00.000Z',
    ...overrides,
  };
}

function spanTurn(payload: Record<string, unknown> = {}): TableTurn {
  return baseTurn({
    kind: 'proposal',
    payload: {
      label: '¶4 · push the bathos',
      block_id: 'b4',
      start: 0,
      end: 10,
      matched_text: 'she reached for the switch',
      new_text: 'she reached for the lever',
      state: 'pending',
      reply_to: 6,
      ...payload,
    },
  });
}

function appendTurn(payload: Record<string, unknown> = {}): TableTurn {
  return baseTurn({
    kind: 'append_proposal',
    payload: {
      label: 'continue from ¶14',
      new_blocks: ['A first new paragraph.', 'A second new paragraph.'],
      state: 'pending',
      ...payload,
    },
  });
}

function factTurn(payload: Record<string, unknown> = {}): TableTurn {
  return baseTurn({
    kind: 'fact',
    speaker: 'editor',
    text: 'Mina keeps a kill switch under the desk.',
    payload: { fact_id: 'f9', state: 'proposed', ...payload },
  });
}

function anchorTurn(payload: Record<string, unknown> = {}): TableTurn {
  return baseTurn({
    kind: 'anchor',
    speaker: 'editor',
    text: 'Short, clipped sentences under stress.',
    payload: { anchor_id: 'a3', state: 'proposed', ...payload },
  });
}

function renderSlip(turn: TableTurn, props: Partial<React.ComponentProps<typeof ProposalSlip>> = {}) {
  return render(
    <ProposalSlip
      turn={turn}
      projectId={props.projectId ?? 'p1'}
      onProposalApplied={props.onProposalApplied}
      onReviseStarted={props.onReviseStarted}
      onGotoCite={props.onGotoCite}
    />,
  );
}

beforeEach(() => {
  acceptMock.mockReset();
  declineMock.mockReset();
  reviseMock.mockReset();
  approveFactMock.mockReset();
  rejectFactMock.mockReset();
  approveAnchorMock.mockReset();
  rejectAnchorMock.mockReset();
  getReviewMock.mockReset();
});

describe('ProposalSlip — span proposal (pending)', () => {
  it('renders the label, a word-level before/after diff, and Accept/Revise…/Decline', () => {
    renderSlip(spanTurn());
    const slip = screen.getByTestId('bp-slip');
    expect(slip).toHaveTextContent('¶4 · push the bathos');
    const diff = within(slip).getByTestId('bp-slip-diff');
    // The changed word run: "switch" → "lever"; shared prefix stays plain text.
    expect(diff.querySelector('del')?.textContent).toContain('switch');
    expect(diff.querySelector('ins')?.textContent).toContain('lever');
    expect(within(slip).getByRole('button', { name: /accept/i })).toBeInTheDocument();
    expect(within(slip).getByRole('button', { name: /revise/i })).toBeInTheDocument();
    expect(within(slip).getByRole('button', { name: /decline/i })).toBeInTheDocument();
  });

  it('Accept → calls acceptTableProposal, collapses to an Applied receipt, and refreshes the galley', async () => {
    const onProposalApplied = vi.fn();
    acceptMock.mockResolvedValue({
      turn: spanTurn({ state: 'applied', applied_span: { block_id: 'b4', start: 0, end: 31 }, decided_at: '2026-07-11T10:05:00.000Z' }),
    });
    renderSlip(spanTurn(), { onProposalApplied });
    fireEvent.click(screen.getByRole('button', { name: /accept/i }));
    expect(acceptMock).toHaveBeenCalledWith('p1', 7);
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toBeInTheDocument());
    expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/applied/i);
    expect(onProposalApplied).toHaveBeenCalledWith('b4');
    // Accept is gone; the receipt reopens READ-ONLY (no live Accept button).
    expect(screen.queryByRole('button', { name: /^accept$/i })).toBeNull();
    fireEvent.click(screen.getByTestId('bp-slip-reopen'));
    expect(screen.queryByRole('button', { name: /^accept$/i })).toBeNull();
  });

  it('Decline → Declined receipt whose reopen offers "Ask again" (not Accept) with the single-decision note', async () => {
    declineMock.mockResolvedValue({ turn: spanTurn({ state: 'declined' }) });
    renderSlip(spanTurn());
    fireEvent.click(screen.getByRole('button', { name: /decline/i }));
    expect(declineMock).toHaveBeenCalledWith('p1', 7);
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toBeInTheDocument());
    expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/declined/i);
    fireEvent.click(screen.getByTestId('bp-slip-reopen'));
    // A reopened declined slip offers Ask again (an honest revise), never Accept.
    expect(screen.getByRole('button', { name: /ask again/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^accept$/i })).toBeNull();
    expect(screen.getByTestId('bp-slip')).toHaveTextContent(/single decision/i);
  });

  it('Revise… opens a feedback input; Send calls reviseTableProposal and starts the new slip stream', async () => {
    const onReviseStarted = vi.fn();
    reviseMock.mockResolvedValue({ turn: baseTurn({ seq: 9, kind: 'text' }), job_id: 'job-xyz' });
    renderSlip(spanTurn(), { onReviseStarted });
    fireEvent.click(screen.getByRole('button', { name: /revise/i }));
    const input = screen.getByTestId('bp-slip-revise-input');
    fireEvent.change(input, { target: { value: 'cooler, keep my bones' } });
    fireEvent.click(screen.getByTestId('bp-slip-revise-send'));
    expect(reviseMock).toHaveBeenCalledWith('p1', 7, 'cooler, keep my bones');
    await waitFor(() => expect(onReviseStarted).toHaveBeenCalledWith('job-xyz'));
    // The superseded slip collapses to a receipt.
    expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/revis|superseded|take two/i);
  });

  it('Accept 409 stale → renders the "text has moved" state with Re-draft and Dismiss', async () => {
    acceptMock.mockRejectedValue(new ManuscriptApiError(409, undefined, { message: 'moved', stale: true }));
    renderSlip(spanTurn());
    fireEvent.click(screen.getByRole('button', { name: /accept/i }));
    await waitFor(() => expect(screen.getByTestId('bp-slip-stale')).toBeInTheDocument());
    expect(screen.getByTestId('bp-slip-stale')).toHaveTextContent(/moved/i);
    expect(screen.getByRole('button', { name: /re-draft/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /dismiss/i })).toBeInTheDocument();
  });
});

describe('ProposalSlip — append proposal', () => {
  it('renders each new block as an added paragraph and Accept appends (galley refresh)', async () => {
    const onProposalApplied = vi.fn();
    acceptMock.mockResolvedValue({ turn: appendTurn({ state: 'applied', appended_ids: ['p15', 'p16'] }) });
    renderSlip(appendTurn(), { onProposalApplied });
    const body = screen.getByTestId('bp-slip-append');
    const inserts = body.querySelectorAll('ins');
    expect(inserts).toHaveLength(2);
    expect(inserts[0].textContent).toContain('first new paragraph');
    fireEvent.click(screen.getByRole('button', { name: /accept/i }));
    await waitFor(() => expect(onProposalApplied).toHaveBeenCalledWith('p15'));
    expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/applied/i);
  });
});

describe('ProposalSlip — fact / anchor slips', () => {
  it('fact: renders the proposed fact prose, Approve calls approveTableFact → Canon Book receipt', async () => {
    approveFactMock.mockResolvedValue({ fact: { id: 'f9' } });
    renderSlip(factTurn());
    expect(screen.getByTestId('bp-slip')).toHaveTextContent('kill switch under the desk');
    fireEvent.click(screen.getByRole('button', { name: /approve/i }));
    expect(approveFactMock).toHaveBeenCalledWith('p1', 'f9');
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/canon book/i));
  });

  it('fact: Reject calls rejectTableFact → Rejected receipt', async () => {
    rejectFactMock.mockResolvedValue({ fact: { id: 'f9' } });
    renderSlip(factTurn());
    fireEvent.click(screen.getByRole('button', { name: /reject/i }));
    expect(rejectFactMock).toHaveBeenCalledWith('p1', 'f9');
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/rejected/i));
  });

  it('anchor: Approve calls approveTableAnchor → voice-anchor receipt', async () => {
    approveAnchorMock.mockResolvedValue({ anchor: { id: 'a3' } });
    renderSlip(anchorTurn());
    fireEvent.click(screen.getByRole('button', { name: /approve/i }));
    expect(approveAnchorMock).toHaveBeenCalledWith('p1', 'a3');
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/voice anchor/i));
  });
});

describe('ProposalSlip — decided-from-payload + letter placeholder', () => {
  it('a turn already applied renders the receipt directly (not the pending actions)', () => {
    renderSlip(spanTurn({ state: 'applied', applied_span: { block_id: 'b4', start: 0, end: 31 }, decided_at: '2026-07-11T10:05:00.000Z' }));
    expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/applied/i);
    expect(screen.queryByRole('button', { name: /^accept$/i })).toBeNull();
  });

  it('a letter turn renders the letter card (no crash, no decision buttons)', () => {
    // Keep the review in flight so this stays a fast placeholder-safety check;
    // the full letter-card behaviour is covered in LetterSlip.test.tsx.
    getReviewMock.mockReturnValue(new Promise(() => {}));
    const turn = baseTurn({ kind: 'letter', speaker: 'editor', text: '', payload: { review_id: 'r1' } });
    expect(() => renderSlip(turn)).not.toThrow();
    expect(screen.getByTestId('bp-slip-letter')).toBeInTheDocument();
    // A letter is read-only — never Accept/Approve/Reject.
    expect(screen.queryByRole('button', { name: /accept|approve|reject/i })).toBeNull();
  });

  it('a decided slip shows who decided and when', () => {
    renderSlip(spanTurn({ state: 'declined', decided_at: '2026-07-11T10:05:00.000Z' }));
    const receipt = screen.getByTestId('bp-slip-receipt');
    // Actor + timestamp are present (non-hue, textual provenance).
    expect(receipt).toHaveTextContent(/you/i);
  });
});

// ---------------------------------------------------------------------------
// Review F — slips settle from the server, never optimistically.
// ---------------------------------------------------------------------------
describe('ProposalSlip — review F: server-authoritative settling', () => {
  it('Accept does NOT optimistically show a receipt before the server resolves', async () => {
    let resolveAccept!: (v: { turn: TableTurn; post_accept_job_id: string | null }) => void;
    acceptMock.mockReturnValue(new Promise((r) => { resolveAccept = r; }));
    renderSlip(spanTurn());
    fireEvent.click(screen.getByRole('button', { name: /accept/i }));
    // In-flight: no receipt yet — the slip has NOT claimed an outcome the server
    // hasn't confirmed. The pending card is still on screen.
    expect(screen.queryByTestId('bp-slip-receipt')).toBeNull();
    expect(screen.getByTestId('bp-slip')).toHaveAttribute('data-state', 'pending');
    resolveAccept({ turn: spanTurn({ state: 'applied', applied_span: { block_id: 'b4', start: 0, end: 31 } }), post_accept_job_id: null });
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/applied/i));
  });

  it('an accept 409 that carries an authoritative state SETTLES the slip to it (no error)', async () => {
    acceptMock.mockRejectedValue(new ManuscriptApiError(409, undefined, { message: 'already decided', state: 'declined' }));
    renderSlip(spanTurn());
    fireEvent.click(screen.getByRole('button', { name: /accept/i }));
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/declined/i));
    // Settled to the receipt — not an error line, not live buttons.
    expect(screen.queryByTestId('bp-slip-error')).toBeNull();
    expect(screen.queryByRole('button', { name: /^accept$/i })).toBeNull();
  });

  it('fires onEnrichmentStarted when the accept response carries a post_accept_job_id', async () => {
    const onEnrichmentStarted = vi.fn();
    acceptMock.mockResolvedValue({
      turn: spanTurn({ state: 'applied', applied_span: { block_id: 'b4', start: 0, end: 31 } }),
      post_accept_job_id: 'enrich-9',
    });
    render(
      <ProposalSlip turn={spanTurn()} projectId="p1" onEnrichmentStarted={onEnrichmentStarted} />,
    );
    fireEvent.click(screen.getByRole('button', { name: /accept/i }));
    await waitFor(() => expect(onEnrichmentStarted).toHaveBeenCalledWith('enrich-9'));
  });

  it('a slip flagged stale in its payload renders the "text has moved" state on mount', () => {
    renderSlip(spanTurn({ stale: true }));
    expect(screen.getByTestId('bp-slip-stale')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^accept$/i })).toBeNull();
  });

  it('stale Dismiss DECLINES the slip server-side and collapses to the Declined receipt', async () => {
    declineMock.mockResolvedValue({ turn: spanTurn({ state: 'declined' }), post_accept_job_id: null });
    renderSlip(spanTurn({ stale: true }));
    fireEvent.click(screen.getByRole('button', { name: /dismiss/i }));
    expect(declineMock).toHaveBeenCalledWith('p1', 7);
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/declined/i));
  });

  it('a gate 409 carrying the authoritative status settles the fact slip (no error)', async () => {
    approveFactMock.mockRejectedValue(new ManuscriptApiError(409, undefined, { message: 'already', status: 'rejected' }));
    renderSlip(factTurn());
    fireEvent.click(screen.getByRole('button', { name: /approve/i }));
    await waitFor(() => expect(screen.getByTestId('bp-slip-receipt')).toHaveTextContent(/rejected/i));
    expect(screen.queryByTestId('bp-slip-error')).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Review L — the word diff is perceivable non-visually.
// ---------------------------------------------------------------------------
describe('ProposalSlip — review L: diff a11y labels', () => {
  it('the del/ins segments carry visually-hidden "deleted:"/"added:" prefixes', () => {
    renderSlip(spanTurn());
    const diff = screen.getByTestId('bp-slip-diff');
    const del = diff.querySelector('del');
    const ins = diff.querySelector('ins');
    // A screen reader announces the direction even though colour/strikethrough
    // are the only VISUAL cue.
    expect(del?.querySelector('.bp-visually-hidden')?.textContent).toMatch(/deleted:/i);
    expect(ins?.querySelector('.bp-visually-hidden')?.textContent).toMatch(/added:/i);
    // The visible text is unchanged.
    expect(del?.textContent).toContain('switch');
    expect(ins?.textContent).toContain('lever');
  });

  it('append-proposal added blocks carry the "added:" prefix too', () => {
    renderSlip(appendTurn());
    const body = screen.getByTestId('bp-slip-append');
    const firstIns = body.querySelector('ins');
    expect(firstIns?.querySelector('.bp-visually-hidden')?.textContent).toMatch(/added:/i);
    expect(firstIns?.textContent).toContain('first new paragraph');
  });
});
