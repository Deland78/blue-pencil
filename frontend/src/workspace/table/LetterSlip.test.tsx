import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, within, fireEvent } from '@testing-library/react';

import { LetterSlip } from './LetterSlip';
import { ManuscriptApiError, type ReviewDetail, type Issue, type TableTurn } from '../api';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return { ...actual, getReview: vi.fn() };
});

const getReviewMock = api.getReview as unknown as ReturnType<typeof vi.fn>;

function issue(over: Partial<Issue> = {}): Issue {
  return {
    id: 'i1',
    review_id: 'r1',
    project_id: 'p1',
    severity: 'must',
    dimension: 'craft',
    summary: 'Cut the six-sentence gloss on the reversal.',
    quote: 'The movement was controlled',
    anchor: { block_id: 'b9', start: 0, end: 10, matched_text: 'x' },
    rule_ids: [],
    state: 'open',
    thread: [],
    ...over,
  };
}

function review(over: Partial<ReviewDetail> = {}): ReviewDetail {
  return {
    id: 'r1',
    project_id: 'p1',
    version_number: 4,
    depth: 'letter',
    letter_md:
      'Dear writer,\n\nThis draft has real bones. The countdown does quiet work.\n\n## The plan',
    scorecard: [
      { dimension: 'structure_tension', score: 8, anchor_sentence: 'a', move_up: 'Compress it.', rule_ids: [] },
      { dimension: 'craft', score: 7, anchor_sentence: 'b', move_up: 'Trust the drama.', rule_ids: [] },
    ],
    status: 'complete',
    job_id: 'job-1',
    anchored: [issue()],
    general_notes: [
      issue({ id: 'g1', severity: 'should', summary: 'A general note with no anchor.', anchor: null }),
    ],
    ...over,
  };
}

function letterTurn(payload: Record<string, unknown> = { review_id: 'r1' }): TableTurn {
  return {
    id: 'lt1',
    project_id: 'p1',
    seq: 9,
    speaker: 'editor',
    kind: 'letter',
    text: '',
    quotes: [],
    addressed: null,
    created_at: '2026-07-11T10:00:00.000Z',
    payload,
  };
}

function renderSlip(turn: TableTurn, onGotoCite = vi.fn()) {
  render(<LetterSlip turn={turn} projectId="p1" onGotoCite={onGotoCite} />);
  return { onGotoCite };
}

beforeEach(() => {
  getReviewMock.mockReset();
});

describe('LetterSlip — the delivery card', () => {
  it('fetches the review and renders the opening excerpt (the hook, not the salutation)', async () => {
    getReviewMock.mockResolvedValue(review());
    renderSlip(letterTurn());
    expect(getReviewMock).toHaveBeenCalledWith('p1', 'r1');
    const open = await screen.findByTestId('bp-ls-open');
    expect(open).toHaveTextContent(/this draft has real bones/i);
    // The bare greeting is skipped — the excerpt is the editor's read.
    expect(open).not.toHaveTextContent(/dear writer/i);
    // Plan count summarizes the open issues by rank.
    expect(open).toHaveTextContent(/1 Must/);
    expect(open).toHaveTextContent(/1 Should/);
  });

  it('"Read the letter →" fires the doc switch to the letter', async () => {
    getReviewMock.mockResolvedValue(review());
    const { onGotoCite } = renderSlip(letterTurn());
    const read = await screen.findByTestId('bp-ls-read');
    fireEvent.click(read);
    expect(onGotoCite).toHaveBeenCalledWith('letter', 'lt-r1-open-0');
  });

  it('is collapsed by default; expand reveals scores + the plan', async () => {
    getReviewMock.mockResolvedValue(review());
    renderSlip(letterTurn());
    await screen.findByTestId('bp-ls-open');
    // Collapsed: no scores yet.
    expect(screen.queryByTestId('bp-ls-scores')).toBeNull();
    fireEvent.click(screen.getByTestId('bp-ls-toggle'));
    const scores = screen.getByTestId('bp-ls-scores');
    expect(scores).toHaveTextContent(/Structure Tension/);
    expect(scores).toHaveTextContent('8');
    // The plan lists the open issues as notes.
    expect(within(scores).getAllByTestId('bp-ls-note')).toHaveLength(2);
  });

  it('a plan note with a manuscript anchor jumps to that block; a general note jumps to its letter pid', async () => {
    getReviewMock.mockResolvedValue(review());
    const { onGotoCite } = renderSlip(letterTurn());
    await screen.findByTestId('bp-ls-open');
    fireEvent.click(screen.getByTestId('bp-ls-toggle'));
    const notes = screen.getAllByTestId('bp-ls-note');
    // Anchored (must) note → manuscript block.
    fireEvent.click(notes[0]);
    expect(onGotoCite).toHaveBeenCalledWith('manuscript', 'b9');
    // General (should) note, no anchor → its plan-{id} pid in the letter.
    fireEvent.click(notes[1]);
    expect(onGotoCite).toHaveBeenCalledWith('letter', 'plan-g1');
  });

  it('shows a loading state while the review is in flight, then no decision buttons', async () => {
    let resolve!: (r: ReviewDetail) => void;
    getReviewMock.mockReturnValue(new Promise((r) => { resolve = r; }));
    renderSlip(letterTurn());
    expect(screen.getByTestId('bp-letter-slip-loading')).toBeInTheDocument();
    // A letter is read-only — never an Accept/Approve/Reject.
    expect(screen.queryByRole('button', { name: /accept|approve|reject/i })).toBeNull();
    resolve(review());
    await screen.findByTestId('bp-ls-open');
  });

  it('shows an error state with Retry that re-fetches', async () => {
    getReviewMock.mockRejectedValueOnce(new ManuscriptApiError(500, 'boom'));
    renderSlip(letterTurn());
    await screen.findByTestId('bp-letter-slip-error');
    expect(screen.getByTestId('bp-letter-slip-error')).toHaveTextContent(/boom/);
    getReviewMock.mockResolvedValueOnce(review());
    fireEvent.click(screen.getByTestId('bp-letter-slip-retry'));
    await screen.findByTestId('bp-ls-open');
    expect(getReviewMock).toHaveBeenCalledTimes(2);
  });

  it('renders a blank-letter empty state when the review carries no prose or scores', async () => {
    getReviewMock.mockResolvedValue(review({ letter_md: '', scorecard: [] }));
    renderSlip(letterTurn());
    await screen.findByTestId('bp-letter-slip-empty');
    expect(screen.getByTestId('bp-slip-letter')).toBeInTheDocument();
  });

  it('never fetches when the payload carries no review_id (honest fallback, no spinner)', () => {
    renderSlip(letterTurn({}));
    expect(getReviewMock).not.toHaveBeenCalled();
    expect(screen.getByTestId('bp-letter-slip-empty')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-letter-slip-loading')).toBeNull();
  });

  it('the blank-letter empty state "Read the letter" JUST opens the letter doc (no doomed pid)', async () => {
    getReviewMock.mockResolvedValue(review({ letter_md: '', scorecard: [] }));
    const { onGotoCite } = renderSlip(letterTurn());
    await screen.findByTestId('bp-letter-slip-empty');
    fireEvent.click(screen.getByTestId('bp-ls-read'));
    // Opens the galley Letter doc via its stable empty-state pid — never a
    // scroll-to-pid that can't resolve for a blank letter.
    expect(onGotoCite).toHaveBeenCalledWith('letter', 'lt-empty');
  });
});

// ---------------------------------------------------------------------------
// Review G — the letter card renders from the turn PAYLOAD first (hook + note
// counts) with NO mount fetch; the review fetch happens only on Expand.
// ---------------------------------------------------------------------------
describe('LetterSlip — review G: payload-first delivery', () => {
  const payloadTurn = () =>
    letterTurn({
      review_id: 'r1',
      hook: 'This draft has real bones.',
      note_counts: { must: 1, should: 2, strength: 1 },
    });

  it('renders the hook + severity counts from the payload WITHOUT fetching the review', () => {
    renderSlip(payloadTurn());
    // No mount fetch — the card reads straight from the payload.
    expect(getReviewMock).not.toHaveBeenCalled();
    const open = screen.getByTestId('bp-ls-open');
    expect(open).toHaveTextContent(/this draft has real bones/i);
    const counts = screen.getByTestId('bp-ls-count');
    expect(counts).toHaveTextContent(/1 must/i);
    expect(counts).toHaveTextContent(/2 should/i);
    expect(counts).toHaveTextContent(/1 strength/i);
    // No spinner on mount.
    expect(screen.queryByTestId('bp-letter-slip-loading')).toBeNull();
  });

  it('fetches the review ONLY on Expand (the scores + plan live on it)', async () => {
    getReviewMock.mockResolvedValue(review());
    renderSlip(payloadTurn());
    expect(getReviewMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('bp-ls-toggle'));
    // Now the fetch fires and the scores render.
    expect(getReviewMock).toHaveBeenCalledWith('p1', 'r1');
    const scores = await screen.findByTestId('bp-ls-scores');
    expect(scores).toHaveTextContent(/Structure Tension/);
    expect(within(scores).getAllByTestId('bp-ls-note').length).toBeGreaterThan(0);
  });

  it('a legacy letter (no payload hook) still fetches on mount', () => {
    getReviewMock.mockReturnValue(new Promise(() => {}));
    renderSlip(letterTurn({ review_id: 'r1' }));
    expect(getReviewMock).toHaveBeenCalledWith('p1', 'r1');
  });
});

// ---------------------------------------------------------------------------
// Fix J — the Dismiss control only ever appears on a DELIVERED card. A loading
// skeleton or an error card must not offer to dismiss a letter the writer
// hasn't actually seen yet.
// ---------------------------------------------------------------------------
describe('LetterSlip — Fix J: no Dismiss on loading/error skeletons', () => {
  it('shows no Dismiss control while the review is loading', () => {
    getReviewMock.mockReturnValue(new Promise(() => {}));
    renderSlip(letterTurn());
    expect(screen.getByTestId('bp-letter-slip-loading')).toBeInTheDocument();
    expect(screen.queryByTestId(/^bp-turn-dismiss/)).toBeNull();
  });

  it('shows no Dismiss control in the error state', async () => {
    getReviewMock.mockRejectedValueOnce(new ManuscriptApiError(500, 'boom'));
    renderSlip(letterTurn());
    await screen.findByTestId('bp-letter-slip-error');
    expect(screen.queryByTestId(/^bp-turn-dismiss/)).toBeNull();
  });

  it('shows the Dismiss control once the letter is delivered (payload-first)', () => {
    const delivered = letterTurn({
      review_id: 'r1',
      hook: 'This draft has real bones.',
      note_counts: { must: 1 },
    });
    renderSlip(delivered);
    expect(screen.getByTestId(`bp-turn-dismiss-${delivered.seq}`)).toBeInTheDocument();
  });
});
