import { describe, it, expect, beforeEach, vi } from 'vitest';
import { createRef } from 'react';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';

import { TablePane, type TablePaneHandle } from './TablePane';
import { ManuscriptApiError, type TableTurn } from '../api';
import type { LiveTableTurn, UseTableStreamResult } from './useTableStream';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    listAllTableTurns: vi.fn(),
    listTableTurns: vi.fn(),
    clearTableTurns: vi.fn(),
    postTableTurn: vi.fn(),
    replyTableTurn: vi.fn(),
    interjectTableTurn: vi.fn(),
    requestLetter: vi.fn(),
    getConcept: vi.fn(),
    listJobs: vi.fn(),
    getJob: vi.fn(),
    acceptTableProposal: vi.fn(),
    takePitch: vi.fn(),
    declinePitch: vi.fn(),
    steerRiff: vi.fn(),
  };
});

// The live SSE reducer is mocked so tests drive streaming/failed state directly
// (jsdom has no EventSource). `streamState` is the value the hook returns; tests
// mutate it and rerender to simulate the stream advancing. `hookArgs` captures
// the args the pane passed the hook (so a re-attach to a job_id is observable).
const resetMock = vi.fn();
let streamState: UseTableStreamResult = {
  liveTurns: [],
  streaming: false,
  failed: false,
  error: null,
  connectionLost: false,
  reset: resetMock,
};
let hookArgs: { jobId: string | null; projectId: string } | null = null;
vi.mock('./useTableStream', () => ({
  useTableStream: (args: { jobId: string | null; projectId: string }) => {
    hookArgs = args;
    return streamState;
  },
}));

function setStream(partial: Partial<UseTableStreamResult>): void {
  streamState = { ...streamState, ...partial };
}

/** Flush pending promise chains + 0-delay timers under fake timers, inside act
 *  so React commits every resulting state update before assertions/queries. */
async function flushTimers(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 8; i++) {
       
      await vi.advanceTimersByTimeAsync(0);
    }
  });
}

const listMock = api.listAllTableTurns as unknown as ReturnType<typeof vi.fn>;
const tailMock = api.listTableTurns as unknown as ReturnType<typeof vi.fn>;
const clearMock = api.clearTableTurns as unknown as ReturnType<typeof vi.fn>;
const postMock = api.postTableTurn as unknown as ReturnType<typeof vi.fn>;
const replyMock = api.replyTableTurn as unknown as ReturnType<typeof vi.fn>;
const interjectMock = api.interjectTableTurn as unknown as ReturnType<typeof vi.fn>;
const listJobsMock = api.listJobs as unknown as ReturnType<typeof vi.fn>;
const requestLetterMock = api.requestLetter as unknown as ReturnType<typeof vi.fn>;
const getConceptMock = api.getConcept as unknown as ReturnType<typeof vi.fn>;
const getJobMock = api.getJob as unknown as ReturnType<typeof vi.fn>;
const acceptMock = api.acceptTableProposal as unknown as ReturnType<typeof vi.fn>;
const takeMock = api.takePitch as unknown as ReturnType<typeof vi.fn>;
const declineMock = api.declinePitch as unknown as ReturnType<typeof vi.fn>;
const steerMock = api.steerRiff as unknown as ReturnType<typeof vi.fn>;

function storedTurn(overrides: Partial<TableTurn> = {}): TableTurn {
  return {
    id: 'server-1',
    project_id: 'p1',
    seq: 1,
    speaker: 'author',
    kind: 'text',
    text: 'a stored line',
    quotes: [],
    addressed: 'editor',
    created_at: '2026-07-10T12:00:00.000Z',
    ...overrides,
  };
}

function liveRow(overrides: Partial<LiveTableTurn> = {}): LiveTableTurn {
  // In-flight is derived from `!done` — there is no per-row `streaming` field.
  return { seq: 2, speaker: 'editor', text: '', done: false, ...overrides };
}

function renderPane(props: Partial<React.ComponentProps<typeof TablePane>> = {}) {
  return render(
    <TablePane
      projectId={props.projectId ?? 'p1'}
      quotes={props.quotes ?? []}
      onRemoveQuote={props.onRemoveQuote ?? vi.fn()}
      onSent={props.onSent ?? vi.fn()}
      onGotoCite={props.onGotoCite}
      onTurnSettled={props.onTurnSettled}
      onLetterSettled={props.onLetterSettled}
      getManuscriptEmpty={props.getManuscriptEmpty ?? (() => false)}
      getActiveDoc={props.getActiveDoc}
      paneRef={props.paneRef}
    />,
  );
}

beforeEach(() => {
  listMock.mockReset();
  tailMock.mockReset();
  tailMock.mockResolvedValue([]);
  clearMock.mockReset();
  clearMock.mockResolvedValue({ deleted: 1 });
  postMock.mockReset();
  replyMock.mockReset();
  interjectMock.mockReset();
  listJobsMock.mockReset();
  listJobsMock.mockResolvedValue([]);
  requestLetterMock.mockReset();
  getConceptMock.mockReset();
  getConceptMock.mockResolvedValue({ blocks: [] });
  getJobMock.mockReset();
  acceptMock.mockReset();
  takeMock.mockReset();
  declineMock.mockReset();
  steerMock.mockReset();
  resetMock.mockReset();
  hookArgs = null;
  streamState = { liveTurns: [], streaming: false, failed: false, error: null, connectionLost: false, reset: resetMock };
});

describe('TablePane — rehydrate', () => {
  it('shows a loading state, then renders persisted turns from listTableTurns (DM3)', async () => {
    let resolve!: (t: TableTurn[]) => void;
    listMock.mockReturnValue(new Promise((r) => { resolve = r; }));
    renderPane();
    expect(screen.getByTestId('bp-table-loading')).toBeInTheDocument();
    resolve([storedTurn({ text: 'welcome back to the table' })]);
    expect(await screen.findByText(/welcome back to the table/)).toBeInTheDocument();
    expect(listMock).toHaveBeenCalledWith('p1');
  });

  it('shows an honest empty-table first-run state when there are no turns', async () => {
    listMock.mockResolvedValue([]);
    renderPane();
    expect(await screen.findByTestId('bp-empty-table')).toBeInTheDocument();
    expect(screen.getByTestId('bp-empty-table')).toHaveTextContent(/bring it to the table/i);
  });

  it('K3: a persistent aria-live region exists on an idle table (before any streaming)', async () => {
    listMock.mockResolvedValue([]);
    renderPane();
    await screen.findByTestId('bp-empty-table');
    // The live region is present BEFORE any content mutates, so a later reply's
    // arrival is announced. Colourblind-/SR-safe: it is a real polite region.
    const live = screen.getByTestId('bp-table-live');
    expect(live).toHaveAttribute('aria-live', 'polite');
  });

  it('shows an error state with a working Retry on a failed rehydrate', async () => {
    listMock.mockRejectedValueOnce(new api.ManuscriptApiError(0, 'offline'));
    renderPane();
    const err = await screen.findByTestId('bp-table-error');
    expect(err).toHaveTextContent(/offline/);
    listMock.mockResolvedValueOnce([storedTurn({ text: 'second try' })]);
    fireEvent.click(within(err).getByRole('button', { name: /retry/i }));
    expect(await screen.findByText(/second try/)).toBeInTheDocument();
  });

  it('the "table is being set" hint is GONE (removed in Phase 2)', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockResolvedValue({ turn: storedTurn({ text: 'hello table' }), job_id: 'j1' });
    renderPane();
    await screen.findByTestId('bp-empty-table');
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'hello table' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await screen.findByText(/hello table/);
    expect(screen.queryByTestId('bp-table-hint')).toBeNull();
  });
});

describe('TablePane — send + streaming reply', () => {
  it('appends the author turn, then a streaming editor row that finalizes with citation chips', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockResolvedValue({
      turn: storedTurn({ id: 'a1', seq: 1, text: 'is this working?' }),
      job_id: 'j1',
    });
    const onTurnSettled = vi.fn();
    const { rerender } = renderPane({ onTurnSettled });
    await screen.findByTestId('bp-empty-table');

    // Send addressed=editor (default persona).
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'is this working?' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    // Author turn reconciled from the POST.
    await waitFor(() => expect(screen.getByText('is this working?')).toBeInTheDocument());
    await waitFor(() => expect(postMock).toHaveBeenCalledWith('p1', expect.objectContaining({
      text: 'is this working?', addressed: 'editor',
    })));

    // The editor's reply streams in — a live row with a caret.
    await act(async () => {
      setStream({ liveTurns: [liveRow({ seq: 2, speaker: 'editor', text: 'It lan' })], streaming: true });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} onTurnSettled={onTurnSettled} />);
      await Promise.resolve();
    });
    const streamingRow = screen.getByTestId('bp-msg-writing').closest('.bp-msg');
    expect(streamingRow).toHaveClass('bp-msg-editor');
    expect(within(streamingRow as HTMLElement).getByTestId('bp-caret')).toBeInTheDocument();

    // The job finishes: stream closes, the finalized editor turn (with a
    // citation) is folded in from a TAIL refetch (turns after the known seq 1),
    // NOT a full re-page from scratch.
    tailMock.mockResolvedValue([
      storedTurn({
        id: 'e1', seq: 2, speaker: 'editor', text: 'It lands.',
        citations: [{ doc: 'manuscript', ref_id: 'b1' }],
      }),
    ]);
    await act(async () => {
      setStream({
        liveTurns: [liveRow({ seq: 2, speaker: 'editor', text: 'It lands.', done: true })],
        streaming: false,
      });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} onTurnSettled={onTurnSettled} />);
      await Promise.resolve();
      await Promise.resolve();
    });

    // The finalized editor turn shows an interactive citation chip; the cost
    // meter settle callback fired. The tail fetch was scoped past the known seq.
    const chips = await screen.findByTestId('bp-msg-citations');
    expect(within(chips).getByRole('button', { name: /jump to manuscript/i })).toBeInTheDocument();
    expect(tailMock).toHaveBeenCalledWith('p1', 1, expect.any(Number));
    expect(onTurnSettled).toHaveBeenCalled();
    expect(screen.queryByTestId('bp-caret')).toBeNull();
  });

  it('B2/B3: a failed stream re-runs the REPLY for the author turn (never a new author turn) and refetches', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockResolvedValue({
      turn: storedTurn({ id: 'a1', seq: 4, text: 'does the ending land?' }),
      job_id: 'j1',
    });
    replyMock.mockResolvedValue({ job_id: 'j2' });
    const onTurnSettled = vi.fn();
    const { rerender } = renderPane({ onTurnSettled });
    await screen.findByTestId('bp-empty-table');

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'does the ending land?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(postMock).toHaveBeenCalledTimes(1));

    // The reply job fails. On failure the pane refetches the persisted turns
    // (a completed leg renders from the list) and resets stale live rows.
    listMock.mockResolvedValue([storedTurn({ id: 'a1', seq: 4, text: 'does the ending land?' })]);
    await act(async () => {
      setStream({ failed: true, error: "The reply couldn't be completed — try again.", streaming: false });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} onTurnSettled={onTurnSettled} />);
      await Promise.resolve();
    });
    // B3: refetched + cleared the stream's stale rows.
    await waitFor(() => expect(resetMock).toHaveBeenCalled());
    expect(listMock).toHaveBeenCalledTimes(2);
    // H3: a failed leg still bills → the cost meter is settled on this path too.
    await waitFor(() => expect(onTurnSettled).toHaveBeenCalled());

    const slip = await screen.findByTestId('bp-table-slip');
    expect(slip).toHaveTextContent(/couldn't be completed/i);

    // B2: Retry re-runs the reply for the EXISTING author seq — no new POST /turns.
    fireEvent.click(within(slip).getByTestId('bp-table-slip-retry'));
    await waitFor(() => expect(replyMock).toHaveBeenCalledWith('p1', 4));
    expect(postMock).toHaveBeenCalledTimes(1); // still just the one author turn
  });

  it('B4: a persisted system error turn renders as the in-thread slip (survives reload) with a reply Retry', async () => {
    // A durable failure record persisted by the backend for a failed leg.
    listMock.mockResolvedValue([
      storedTurn({ id: 'a1', seq: 4, speaker: 'author', text: 'read the ending' }),
      {
        id: 's1', project_id: 'p1', seq: 5, speaker: 'system', kind: 'text',
        text: "The editor couldn't answer — try again.", quotes: [], addressed: null,
        payload: { error: true, reply_to: 4 },
      } as TableTurn,
    ]);
    replyMock.mockResolvedValue({ job_id: 'j9' });
    renderPane();

    const slip = await screen.findByTestId('bp-table-slip');
    expect(slip).toHaveTextContent(/couldn't answer/i);
    // It is NOT rendered as a normal system chat row.
    expect(screen.queryByText('THE TABLE')).toBeNull();

    fireEvent.click(within(slip).getByTestId('bp-table-slip-retry'));
    await waitFor(() => expect(replyMock).toHaveBeenCalledWith('p1', 4));
  });

  it('B5: job_id:null on an ADDRESSED turn keeps the author turn and offers an inline retry', async () => {
    listMock.mockResolvedValue([]);
    // Addressed to the editor, but the reply job failed to start (job_id null).
    postMock.mockResolvedValue({
      turn: storedTurn({ id: 'a1', seq: 2, text: 'is this working?' }),
      job_id: null,
    });
    replyMock.mockResolvedValue({ job_id: 'j5' });
    renderPane();
    await screen.findByTestId('bp-empty-table');

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'is this working?' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    // The author turn is NOT rolled back.
    await waitFor(() => expect(postMock).toHaveBeenCalled());
    expect(await screen.findByText('is this working?')).toBeInTheDocument();
    // An honest inline "the reply couldn't start" affordance.
    const stalled = await screen.findByTestId('bp-table-stalled');
    expect(stalled).toHaveTextContent(/couldn.t start/i);
    fireEvent.click(within(stalled).getByTestId('bp-table-stalled-retry'));
    await waitFor(() => expect(replyMock).toHaveBeenCalledWith('p1', 2));
  });

  it('B6: a 409 with a job_id re-attaches to the running reply instead of erroring', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockRejectedValueOnce(
      new api.ManuscriptApiError(409, undefined, { message: 'already running', job_id: 'live-7' }),
    );
    renderPane();
    await screen.findByTestId('bp-empty-table');

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'is this working?' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    // Re-attach: the hook is now driven by the running job's id, no error slip.
    await waitFor(() => expect(hookArgs?.jobId).toBe('live-7'));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('"Both" renders two sequential streaming rows in editor then writer ink', async () => {
    listMock.mockResolvedValue([]);
    const { rerender } = renderPane();
    await screen.findByTestId('bp-empty-table');

    await act(async () => {
      setStream({
        streaming: true,
        liveTurns: [
          liveRow({ seq: 2, speaker: 'editor', text: 'The pacing holds.' }),
          liveRow({ seq: 3, speaker: 'writer', text: 'Trimming now.' }),
        ],
      });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />);
      await Promise.resolve();
    });

    const rows = screen.getAllByTestId('bp-msg');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveClass('bp-msg-editor');
    expect(rows[1]).toHaveClass('bp-msg-writer');
    // Both are mid-reply → each carries a caret.
    expect(screen.getAllByTestId('bp-caret')).toHaveLength(2);
  });

  it('a connectionLost stream shows an honest refresh variant (no re-submit)', async () => {
    listMock.mockResolvedValue([storedTurn({ text: 'a line' })]);
    const { rerender } = renderPane();
    await screen.findByText(/a line/);

    await act(async () => {
      setStream({ connectionLost: true, streaming: false });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />);
      await Promise.resolve();
    });
    const slip = await screen.findByTestId('bp-table-slip');
    expect(slip).toHaveTextContent(/connection dropped/i);
    expect(within(slip).getByRole('button', { name: /refresh the table/i })).toBeInTheDocument();
    // Not the re-submit Retry.
    expect(within(slip).queryByTestId('bp-table-slip-retry')).toBeNull();
  });
});

describe('TablePane — optimistic reconcile', () => {
  it('reconciles the optimistic row with the stored turn (server wins), not doubled', async () => {
    listMock.mockResolvedValue([]);
    let resolvePost!: (v: { turn: TableTurn; job_id: string | null }) => void;
    postMock.mockReturnValue(new Promise((r) => { resolvePost = r; }));
    renderPane();
    await screen.findByTestId('bp-empty-table');

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'is this working?' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(await screen.findByText(/is this working\?/)).toBeInTheDocument();
    expect(screen.getAllByTestId('bp-msg')).toHaveLength(1);

    resolvePost({ turn: storedTurn({ id: 'server-9', seq: 3, text: 'is this working?' }), job_id: null });
    await waitFor(() => expect(screen.getByTestId('bp-msg')).toHaveAttribute('data-seq', '3'));
    expect(screen.getAllByTestId('bp-msg')).toHaveLength(1);
  });

  it('rolls back the optimistic row and shows a send error on POST failure', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockRejectedValueOnce(new api.ManuscriptApiError(0, 'offline'));
    const onSent = vi.fn();
    renderPane({ onSent });
    await screen.findByTestId('bp-empty-table');

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'does this land?' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    await screen.findByText(/offline/);
    expect(screen.queryAllByTestId('bp-msg')).toHaveLength(0);
    expect(onSent).not.toHaveBeenCalled();
  });

  it('G1: on mount it re-attaches to a still-running table.turn job with an honest note', async () => {
    listMock.mockResolvedValue([storedTurn({ text: 'a line' })]);
    listJobsMock.mockResolvedValue([
      { id: 'run-3', type: 'table.turn', project_id: 'p1', status: 'running' },
    ]);
    const { rerender } = renderPane();
    await screen.findByText(/a line/);

    // The pane adopts the running job to resume its stream.
    await waitFor(() => expect(hookArgs?.jobId).toBe('run-3'));
    expect(listJobsMock).toHaveBeenCalledWith('p1', expect.objectContaining({ jobType: 'table.turn' }));

    // With the stream now live, an honest "reconnecting" note shows.
    await act(async () => {
      setStream({ streaming: true });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />);
      await Promise.resolve();
    });
    expect(screen.getByTestId('bp-table-reattach-note')).toHaveTextContent(/still being written|reconnecting/i);
  });

  it('G1(review G): on mount it re-adopts a running table-sourced review (letter) job and locks Ask-for-a-read', async () => {
    listMock.mockResolvedValue([storedTurn({ text: 'a line' })]);
    // Only the `review` query returns a running table-sourced job.
    listJobsMock.mockImplementation((_pid: string, opts?: { jobType?: string }) =>
      Promise.resolve(
        opts?.jobType === 'review'
          ? [{ id: 'rev-1', type: 'review', project_id: 'p1', status: 'running', params: { source: 'table' } }]
          : [],
      ),
    );
    const onLetterSettled = vi.fn();
    const { rerender } = renderPane({ onLetterSettled });
    await screen.findByText(/a line/);

    // The pane adopts the running review job to resume its (letter) stream.
    await waitFor(() => expect(hookArgs?.jobId).toBe('rev-1'));
    // "Ask for a read" is locked WITH a visible reason while adopted.
    await waitFor(() => expect(screen.getByTestId('bp-table-askread-btn')).toBeDisabled());
    expect(screen.getByTestId('bp-table-askread-reason')).toBeInTheDocument();

    // Stream opens then settles cleanly → onLetterSettled fires (letter flag was set).
    const paneEl = () => (
      <TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} onLetterSettled={onLetterSettled} />
    );
    await act(async () => {
      setStream({ streaming: true });
      rerender(paneEl());
      await Promise.resolve();
    });
    await act(async () => {
      setStream({ streaming: false });
      rerender(paneEl());
      await Promise.resolve();
      await Promise.resolve();
    });
    await waitFor(() => expect(onLetterSettled).toHaveBeenCalled());
  });

  it('G2: sending WHILE streaming interjects (no new job) and leaves the composer unlocked', async () => {
    listMock.mockResolvedValue([storedTurn({ text: 'a line' })]);
    interjectMock.mockResolvedValue(storedTurn({ id: 'i1', seq: 9, text: 'one more thing' }));
    const { rerender } = renderPane();
    await screen.findByText(/a line/);

    await act(async () => {
      setStream({ streaming: true });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />);
      await Promise.resolve();
    });

    // The composer stays enabled mid-stream (streaming must not lock it).
    const box = screen.getByRole('textbox');
    expect(box).toBeEnabled();
    // A subtle note tells the writer the table will pick their line up.
    expect(screen.getByTestId('bp-table-interject-note')).toHaveTextContent(/pick this up|table/i);

    fireEvent.change(box, { target: { value: 'one more thing' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    // Interject persists an author turn WITHOUT starting a reply job.
    await waitFor(() => expect(interjectMock).toHaveBeenCalledWith(
      'p1', expect.objectContaining({ text: 'one more thing' }),
    ));
    expect(postMock).not.toHaveBeenCalled();
  });

  it('sends the quote chips with the turn and clears the tray on success', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockResolvedValue({ turn: storedTurn(), job_id: null });
    const onSent = vi.fn();
    renderPane({
      onSent,
      quotes: [{ doc: 'manuscript', blockId: 'b3', text: 'a brought fragment' }],
    });
    await screen.findByText(/a brought fragment/);

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'read this with me' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() => expect(postMock).toHaveBeenCalledTimes(1));
    expect(postMock).toHaveBeenCalledWith('p1', expect.objectContaining({
      text: 'read this with me',
      quotes: [{ doc: 'manuscript', blockId: 'b3', text: 'a brought fragment' }],
      addressed: 'editor',
    }));
    await waitFor(() => expect(onSent).toHaveBeenCalledWith([
      { doc: 'manuscript', blockId: 'b3', text: 'a brought fragment' },
    ]));
  });
});

describe('TablePane — Phase 3: Ask for a read', () => {
  it('the "Ask for a read" button posts requestLetter and drives its job stream', async () => {
    listMock.mockResolvedValue([]);
    requestLetterMock.mockResolvedValue({ job_id: 'letter-1', review_id: 'r1' });
    renderPane();
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    await waitFor(() => expect(requestLetterMock).toHaveBeenCalledWith('p1', 'manuscript'));
    // The returned job_id is driven on the SAME jobId path a reply uses.
    await waitFor(() => expect(hookArgs?.jobId).toBe('letter-1'));
  });

  it('is DISABLED WITH A VISIBLE REASON while a job is already running', async () => {
    listMock.mockResolvedValue([]);
    const { rerender } = renderPane();
    await screen.findByTestId('bp-empty-table');

    await act(async () => {
      setStream({ streaming: true });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />);
      await Promise.resolve();
    });

    const btn = screen.getByTestId('bp-table-askread-btn');
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', expect.stringMatching(/one read at a time/i));
    // The reason is VISIBLE, not just a tooltip (honest, not hidden).
    expect(screen.getByTestId('bp-table-askread-reason')).toBeInTheDocument();
  });

  it('a 409 (a review is already running) surfaces the server message', async () => {
    listMock.mockResolvedValue([]);
    requestLetterMock.mockRejectedValue(new ManuscriptApiError(409, 'a review is already running'));
    renderPane();
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    await screen.findByTestId('bp-table-askread-error');
    expect(screen.getByTestId('bp-table-askread-error')).toHaveTextContent(/already running/i);
  });

  it('fires onLetterSettled (and onTurnSettled) when the letter job settles', async () => {
    listMock.mockResolvedValue([]);
    tailMock.mockResolvedValue([]);
    requestLetterMock.mockResolvedValue({ job_id: 'letter-1', review_id: 'r1' });
    const onLetterSettled = vi.fn();
    const onTurnSettled = vi.fn();
    const { rerender } = renderPane({ onLetterSettled, onTurnSettled });
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    await waitFor(() => expect(hookArgs?.jobId).toBe('letter-1'));

    const paneEl = () => (
      <TablePane
        projectId="p1"
        quotes={[]}
        onRemoveQuote={vi.fn()}
        onSent={vi.fn()}
        onLetterSettled={onLetterSettled}
        onTurnSettled={onTurnSettled}
      />
    );
    // Stream opens, then closes cleanly → the settle effect runs.
    await act(async () => {
      setStream({ streaming: true });
      rerender(paneEl());
      await Promise.resolve();
    });
    await act(async () => {
      setStream({ streaming: false });
      rerender(paneEl());
      await Promise.resolve();
      await Promise.resolve();
    });

    await waitFor(() => expect(onLetterSettled).toHaveBeenCalled());
    expect(onTurnSettled).toHaveBeenCalled();
  });
});

describe('TablePane — Task 8: empty-manuscript read offer (c1)', () => {
  it('empty manuscript + non-empty concept: Ask for a read offers the concept read', async () => {
    listMock.mockResolvedValue([]);
    requestLetterMock.mockResolvedValue({ job_id: 'letter-c', review_id: 'rc' });
    getConceptMock.mockResolvedValue({
      blocks: [{ id: 'c1', text: 'A premise.', type: 'paragraph', origin: 'writer' }],
    });
    renderPane({ getManuscriptEmpty: () => true });
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    // The offer appears — no letter fired yet.
    expect(await screen.findByTestId('bp-read-offer')).toHaveTextContent(
      'No manuscript yet — read your concept instead?',
    );
    expect(requestLetterMock).not.toHaveBeenCalled();

    // Confirming reads the CONCEPT (basis: 'concept').
    fireEvent.click(screen.getByTestId('bp-read-offer-confirm'));
    await waitFor(() => expect(requestLetterMock).toHaveBeenCalledWith('p1', 'concept'));
  });

  it('both empty: an honest nothing-to-read state, no call fired', async () => {
    listMock.mockResolvedValue([]);
    getConceptMock.mockResolvedValue({ blocks: [] });
    renderPane({ getManuscriptEmpty: () => true });
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    expect(await screen.findByTestId('bp-read-nothing')).toBeInTheDocument();
    expect(requestLetterMock).not.toHaveBeenCalled();
  });

  it('non-empty manuscript: unchanged manuscript read, no offer', async () => {
    listMock.mockResolvedValue([]);
    requestLetterMock.mockResolvedValue({ job_id: 'letter-m', review_id: 'rm' });
    renderPane({ getManuscriptEmpty: () => false });
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    await waitFor(() => expect(requestLetterMock).toHaveBeenCalledWith('p1', 'manuscript'));
    expect(screen.queryByTestId('bp-read-offer')).toBeNull();
    expect(getConceptMock).not.toHaveBeenCalled();
  });

  it('UNKNOWN emptiness (null, pre-load): fires no read and shows a loading notice (F15)', async () => {
    listMock.mockResolvedValue([]);
    renderPane({ getManuscriptEmpty: () => null });
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    // Unknown emptiness must NOT fire a billed manuscript read over a maybe-empty
    // doc, and must NOT probe the concept — just an honest transient notice.
    expect(await screen.findByTestId('bp-table-askread-error')).toHaveTextContent(
      'Still loading the manuscript — try again in a moment.',
    );
    expect(requestLetterMock).not.toHaveBeenCalled();
    expect(getConceptMock).not.toHaveBeenCalled();
  });
});

describe('TablePane — GW3.5: doc-aware context signal', () => {
  it('stamps context_doc = concept when the writer is on the Concept tab', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockResolvedValue({
      turn: storedTurn({ id: 'a1', seq: 2, text: 'feedback on the concept?' }),
      job_id: 'j1',
    });
    renderPane({ getActiveDoc: () => 'concept' });
    await screen.findByTestId('bp-empty-table');

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'feedback on the concept?' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() => expect(postMock).toHaveBeenCalled());
    expect(postMock).toHaveBeenCalledWith(
      'p1', expect.objectContaining({ contextDoc: 'concept' }),
    );
  });

  it('stamps context_doc = manuscript by default (no active-doc getter)', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockResolvedValue({
      turn: storedTurn({ id: 'a1', seq: 2, text: 'how is the draft?' }),
      job_id: 'j1',
    });
    renderPane();
    await screen.findByTestId('bp-empty-table');

    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'how is the draft?' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() => expect(postMock).toHaveBeenCalled());
    expect(postMock).toHaveBeenCalledWith(
      'p1', expect.objectContaining({ contextDoc: 'manuscript' }),
    );
  });

  it('C fold-in: "Ask for a read" on the Concept tab requests a concept read', async () => {
    listMock.mockResolvedValue([]);
    requestLetterMock.mockResolvedValue({ job_id: 'letter-c', review_id: 'rc' });
    // Manuscript NOT empty — the concept-tab branch must win regardless.
    renderPane({ getActiveDoc: () => 'concept', getManuscriptEmpty: () => false });
    await screen.findByTestId('bp-empty-table');

    fireEvent.click(screen.getByTestId('bp-table-askread-btn'));
    await waitFor(() => expect(requestLetterMock).toHaveBeenCalledWith('p1', 'concept'));
    expect(getConceptMock).not.toHaveBeenCalled();   // no empty-probe on the concept tab
  });
});

describe('TablePane — Phase 3: structured verb post (paneRef.postStructured)', () => {
  it('posts an author turn addressed to the Writer with the quote + a request leg, and drives the reply', async () => {
    listMock.mockResolvedValue([]);
    postMock.mockResolvedValue({
      turn: storedTurn({ id: 'a1', seq: 1, speaker: 'author', text: 'Show me the fix.' }),
      job_id: 'j-fix',
    });
    const paneRef = createRef<TablePaneHandle>();
    renderPane({ paneRef });
    await screen.findByTestId('bp-empty-table');

    act(() => {
      paneRef.current?.postStructured(
        { doc: 'manuscript', blockId: 'b4', text: 'she reached for the switch' },
        { mode: 'proposal', text: 'Show me the fix.' },
      );
    });

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        'p1',
        expect.objectContaining({
          text: 'Show me the fix.',
          addressed: 'writer',
          request: { mode: 'proposal' },
          quotes: [{ doc: 'manuscript', blockId: 'b4', text: 'she reached for the switch' }],
        }),
      ),
    );
    // The Writer's reply job streams back on the returned job_id.
    await waitFor(() => expect(hookArgs?.jobId).toBe('j-fix'));
  });

  it('J: a structured post WHILE streaming shows an honest busy notice (no silent 409)', async () => {
    listMock.mockResolvedValue([]);
    const paneRef = createRef<TablePaneHandle>();
    const { rerender } = renderPane({ paneRef });
    await screen.findByTestId('bp-empty-table');

    // Put the table mid-reply.
    await act(async () => {
      setStream({ streaming: true });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} paneRef={paneRef} />);
      await Promise.resolve();
    });

    act(() => {
      paneRef.current?.postStructured(
        { doc: 'manuscript', blockId: 'b4', text: 'she reached for the switch' },
        { mode: 'proposal', text: 'Show me the fix.' },
      );
    });

    // The post did NOT fire (single-flight); an honest notice is shown instead.
    expect(postMock).not.toHaveBeenCalled();
    expect(screen.getByTestId('bp-table-structured-busy')).toHaveTextContent(/wait for the current reply|pick it up/i);
  });
});

// ---------------------------------------------------------------------------
// Review E — the desk watches post-accept enrichment slips land.
// ---------------------------------------------------------------------------
describe('TablePane — review E: post-accept enrichment poll', () => {
  function pendingProposal(): TableTurn {
    return storedTurn({
      id: 'prop-1',
      seq: 5,
      speaker: 'writer',
      kind: 'proposal',
      text: '',
      addressed: null,
      payload: {
        state: 'pending',
        block_id: 'b4',
        start: 0,
        end: 10,
        matched_text: 'she reached for the switch',
        new_text: 'she reached for the lever',
      },
    });
  }

  it('polls getJob until the enrichment job finishes, then refetches the tail + settles cost', async () => {
    vi.useFakeTimers();
    try {
      listMock.mockResolvedValue([pendingProposal()]);
      acceptMock.mockResolvedValue({
        turn: storedTurn({ id: 'prop-1', seq: 5, speaker: 'writer', kind: 'proposal', payload: { state: 'applied', applied_span: { block_id: 'b4', start: 0, end: 25 } } }),
        post_accept_job_id: 'enrich-1',
      });
      getJobMock
        .mockResolvedValueOnce({ id: 'enrich-1', status: 'queued' })
        .mockResolvedValueOnce({ id: 'enrich-1', status: 'running' })
        .mockResolvedValueOnce({ id: 'enrich-1', status: 'done' });
      const onTurnSettled = vi.fn();
      render(
        <TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} onTurnSettled={onTurnSettled} />,
      );
      // Flush the rehydrate + mount-scan promises so the slip renders.
      await flushTimers();
      fireEvent.click(screen.getByRole('button', { name: /accept/i }));
      // Flush the accept promise → onEnrichmentStarted → the poll is armed.
      await flushTimers();
      tailMock.mockClear(); // ignore any earlier tail; count only the poll's refetch

      await vi.advanceTimersByTimeAsync(3000); // tick 1 — queued
      await vi.advanceTimersByTimeAsync(3000); // tick 2 — running
      await vi.advanceTimersByTimeAsync(3000); // tick 3 — done → settle

      expect(getJobMock).toHaveBeenCalledTimes(3);
      expect(getJobMock).toHaveBeenCalledWith('enrich-1');
      expect(tailMock).toHaveBeenCalledTimes(1);
      expect(onTurnSettled).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('stops polling at the ~60s cap even if the job never reaches a terminal state', async () => {
    vi.useFakeTimers();
    try {
      listMock.mockResolvedValue([pendingProposal()]);
      acceptMock.mockResolvedValue({
        turn: storedTurn({ id: 'prop-1', seq: 5, speaker: 'writer', kind: 'proposal', payload: { state: 'applied', applied_span: { block_id: 'b4', start: 0, end: 25 } } }),
        post_accept_job_id: 'enrich-2',
      });
      getJobMock.mockResolvedValue({ id: 'enrich-2', status: 'running' }); // never terminal
      render(
        <TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />,
      );
      await flushTimers();
      fireEvent.click(screen.getByRole('button', { name: /accept/i }));
      await flushTimers();

      // Run past the 60s ceiling — the poll must give up (bounded), not spin.
      await vi.advanceTimersByTimeAsync(66_000);
      const callsAtCap = getJobMock.mock.calls.length;
      // Advancing further makes NO more getJob calls — polling has stopped.
      await vi.advanceTimersByTimeAsync(30_000);
      expect(getJobMock.mock.calls.length).toBe(callsAtCap);
      // Cap path still refetches the tail once (the slips may have landed).
      expect(tailMock).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('watchEnrichment(jobId) drives the same poll → refetches the tail on terminal (GW3.4 §4.5)', async () => {
    vi.useFakeTimers();
    try {
      listMock.mockResolvedValue([]); // no slips needed — the crosscheck job is external
      getJobMock
        .mockResolvedValueOnce({ id: 'cc-1', status: 'queued' })
        .mockResolvedValueOnce({ id: 'cc-1', status: 'running' })
        .mockResolvedValueOnce({ id: 'cc-1', status: 'done' });
      const onTurnSettled = vi.fn();
      const paneRef = createRef<TablePaneHandle>();
      render(
        <TablePane
          projectId="p1"
          quotes={[]}
          onRemoveQuote={vi.fn()}
          onSent={vi.fn()}
          onTurnSettled={onTurnSettled}
          paneRef={paneRef}
        />,
      );
      await flushTimers();
      tailMock.mockClear();

      // The crosscheck was fired elsewhere (the Canon Book row action) — the pane
      // is asked to WATCH its job so the continuity slip lands promptly.
      act(() => paneRef.current!.watchEnrichment('cc-1'));

      await vi.advanceTimersByTimeAsync(3000); // tick 1 — queued
      await vi.advanceTimersByTimeAsync(3000); // tick 2 — running
      await vi.advanceTimersByTimeAsync(3000); // tick 3 — done → settle

      expect(getJobMock).toHaveBeenCalledWith('cc-1');
      expect(tailMock).toHaveBeenCalledTimes(1);
      expect(onTurnSettled).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

// ---------------------------------------------------------------------------
// Phase 4 — the riff renders nested under its root; pitches Take/Steer/Decline.
// ---------------------------------------------------------------------------
describe('TablePane — riff (Phase 4)', () => {
  const riffThread = (): TableTurn[] => [
    storedTurn({
      id: 'root', seq: 1, speaker: 'author', text: 'Kick this around.',
      payload: { request: { mode: 'riff' } },
    }),
    storedTurn({
      id: 'l1', seq: 2, speaker: 'editor', kind: 'riff', text: 'It could open colder.',
      addressed: null, payload: { reply_to: 1, segment: 1, leg: 1 },
    }),
    storedTurn({
      id: 'l2', seq: 3, speaker: 'writer', kind: 'riff', text: 'Agreed — cut the throat-clearing.',
      addressed: null, payload: { reply_to: 1, segment: 1, leg: 2 },
    }),
    storedTurn({
      id: 'p1', seq: 4, speaker: 'writer', kind: 'riff_pitch', text: 'Open on the phone already ringing.',
      addressed: null, payload: { label: 'Cold open', reply_to: 1, segment: 1, state: 'pending' },
    }),
  ];

  it('nests the legs + pitch inside ONE bordered group under the root, with inks + leg markers', async () => {
    listMock.mockResolvedValue(riffThread());
    renderPane();
    await screen.findByText('Kick this around.');

    const group = screen.getByTestId('bp-riff-group');
    // both legs live in the group with non-hue leg markers
    expect(within(group).getAllByTestId('bp-riff-leg-mark')).toHaveLength(2);
    expect(within(group).getByText(/open colder/)).toBeInTheDocument();
    // the pitch slip is inside the group with its three pending actions
    const slip = within(group).getByTestId('bp-pitch-slip');
    expect(within(slip).getByTestId('bp-pitch-take')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-steer')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-decline')).toBeInTheDocument();
  });

  it('Take fires takePitch, disables the actions in flight, then drives the proposal stream', async () => {
    listMock.mockResolvedValue(riffThread());
    let resolveTake!: (v: { job_id: string | null }) => void;
    takeMock.mockReturnValue(new Promise((r) => { resolveTake = r; }));
    renderPane();
    await screen.findByText('Kick this around.');

    const slip = screen.getByTestId('bp-pitch-slip');
    fireEvent.click(within(slip).getByTestId('bp-pitch-take'));
    await waitFor(() => expect(takeMock).toHaveBeenCalledWith('p1', 4));
    // disabled while the take is in flight (no double-take)
    expect(within(slip).getByTestId('bp-pitch-take')).toBeDisabled();
    expect(within(slip).getByTestId('bp-pitch-decline')).toBeDisabled();

    await act(async () => {
      resolveTake({ job_id: 'prop-9' });
      await Promise.resolve();
    });
    // settles to the taken receipt and drives the resulting proposal job
    await waitFor(() =>
      expect(screen.getByTestId('bp-pitch-receipt')).toHaveAttribute('data-state', 'taken'),
    );
    await waitFor(() => expect(hookArgs?.jobId).toBe('prop-9'));
  });

  it('Steer… opens a one-line input on the group; a mid-reply steer 409s to an honest WAIT note (no false queue)', async () => {
    listMock.mockResolvedValue(riffThread());
    // The steer contract no longer queues: a turn in flight → 409 with the job id.
    steerMock.mockRejectedValue(
      new ManuscriptApiError(409, undefined, { message: 'a turn is running', job_id: 'live-1' }),
    );
    renderPane();
    await screen.findByText('Kick this around.');

    // No steer input until Steer… is pressed.
    expect(screen.queryByTestId('bp-riff-steer-input')).toBeNull();
    fireEvent.click(screen.getByTestId('bp-pitch-steer'));

    const input = await screen.findByTestId('bp-riff-steer-input');
    fireEvent.change(input, { target: { value: 'Make it funnier.' } });
    fireEvent.submit(screen.getByTestId('bp-riff-steer'));

    // steer is keyed on the RIFF ROOT seq (1), not the pitch seq
    await waitFor(() => expect(steerMock).toHaveBeenCalledWith('p1', 1, 'Make it funnier.'));
    // an honest "a turn is in progress — wait" note, never the old false "queued" cue
    expect(await screen.findByTestId('bp-riff-steer-error')).toHaveTextContent(/mid-reply|wait/i);
    expect(screen.queryByTestId('bp-riff-queued-note')).toBeNull();
    // and it re-attaches to the running turn so the writer watches it finish
    await waitFor(() => expect(hookArgs?.jobId).toBe('live-1'));
  });

  it('disables the steer send + shows an honest note while a turn is streaming (a steer cannot land mid-reply)', async () => {
    listMock.mockResolvedValue(riffThread());
    const { rerender } = renderPane();
    await screen.findByText('Kick this around.');

    fireEvent.click(screen.getByTestId('bp-pitch-steer'));
    await screen.findByTestId('bp-riff-steer-input');

    await act(async () => {
      setStream({ streaming: true });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />);
      await Promise.resolve();
    });
    fireEvent.change(screen.getByTestId('bp-riff-steer-input'), { target: { value: 'later' } });
    expect(screen.getByTestId('bp-riff-steer-send')).toBeDisabled();
    expect(screen.getByTestId('bp-riff-steer-busy')).toHaveTextContent(/mid-reply|wait/i);
  });

  it('an idle steer ({job_id}) drives the continuation segment stream instead of queuing', async () => {
    listMock.mockResolvedValue(riffThread());
    steerMock.mockResolvedValue({ job_id: 'seg-2' });
    renderPane();
    await screen.findByText('Kick this around.');

    fireEvent.click(screen.getByTestId('bp-pitch-steer'));
    fireEvent.change(await screen.findByTestId('bp-riff-steer-input'), {
      target: { value: 'Push the other way.' },
    });
    fireEvent.submit(screen.getByTestId('bp-riff-steer'));

    await waitFor(() => expect(hookArgs?.jobId).toBe('seg-2'));
    // no mid-riff queued note on the idle path (the false-promise cue is gone)
    expect(screen.queryByTestId('bp-riff-queued-note')).toBeNull();
  });

  it('J2: a steer supersede flips the still-pending pitch to a receipt via a stored-wins re-read', async () => {
    const thread = riffThread();
    listMock.mockResolvedValueOnce(thread); // mount
    steerMock.mockResolvedValue({ job_id: 'seg-2' });
    // The re-read after steering returns the SAME pitch turn, now superseded — a
    // mutation to an EXISTING turn that a tail-only refetch could never surface.
    const superseded = thread.map((t) =>
      t.kind === 'riff_pitch' ? { ...t, payload: { ...t.payload, state: 'superseded' } } : t,
    );
    listMock.mockResolvedValueOnce(superseded);
    renderPane();
    await screen.findByText('Kick this around.');
    expect(screen.getByTestId('bp-pitch-slip')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('bp-pitch-steer'));
    fireEvent.change(await screen.findByTestId('bp-riff-steer-input'), { target: { value: 'Other way.' } });
    fireEvent.submit(screen.getByTestId('bp-riff-steer'));

    // the pitch collapses to a superseded receipt (no longer interactive)
    await waitFor(() => expect(screen.queryByTestId('bp-pitch-slip')).toBeNull());
    expect(screen.getByTestId('bp-pitch-receipt')).toHaveAttribute('data-state', 'superseded');
  });

  it('B2: a Take whose draft job fails to start (null job_id) arms the stalled-retry banner on its turn seq', async () => {
    listMock.mockResolvedValue(riffThread());
    takeMock.mockResolvedValue({ job_id: null, turn_seq: 4 });
    replyMock.mockResolvedValue({ job_id: 'j-retry' });
    renderPane();
    await screen.findByText('Kick this around.');

    fireEvent.click(screen.getByTestId('bp-pitch-take'));
    await waitFor(() => expect(takeMock).toHaveBeenCalledWith('p1', 4));

    // the existing stalled banner arms on the returned turn seq — not a dead end
    const stalled = await screen.findByTestId('bp-table-stalled');
    fireEvent.click(within(stalled).getByTestId('bp-table-stalled-retry'));
    await waitFor(() => expect(replyMock).toHaveBeenCalledWith('p1', 4));
  });

  it('J1: a finalized LIVE pitch row renders a WORKING Take (callback wired, not a dead control)', async () => {
    listMock.mockResolvedValue([
      storedTurn({ id: 'root', seq: 1, speaker: 'author', text: 'Kick this around.', payload: { request: { mode: 'riff' } } }),
    ]);
    takeMock.mockResolvedValue({ job_id: 'prop-9', turn_seq: 5 });
    const { rerender } = renderPane();
    await screen.findByText('Kick this around.');

    // a finalized (done) live pitch row still on the stream (not yet persisted)
    await act(async () => {
      setStream({
        streaming: false,
        liveTurns: [
          {
            seq: 5, speaker: 'writer', kind: 'riff_pitch', done: true,
            text: 'Open on the phone already ringing.',
            payload: { label: 'Cold open', reply_to: 1, segment: 1, state: 'pending' },
          } as LiveTableTurn,
        ],
      });
      rerender(<TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} />);
      await Promise.resolve();
    });

    const slip = await screen.findByTestId('bp-pitch-slip');
    fireEvent.click(within(slip).getByTestId('bp-pitch-take'));
    await waitFor(() => expect(takeMock).toHaveBeenCalledWith('p1', 5));
    // the Take drives the resulting proposal stream — the callback is wired
    await waitFor(() => expect(hookArgs?.jobId).toBe('prop-9'));
  });

  it('K5: a two-segment riff renders each segment block at its trigger turn (steer → next segment), not all under the root', async () => {
    const thread: TableTurn[] = [
      storedTurn({ id: 'root', seq: 1, speaker: 'author', text: 'Kick this around.', payload: { request: { mode: 'riff' } } }),
      storedTurn({ id: 'l1', seq: 2, speaker: 'editor', kind: 'riff', text: 'Open colder.', addressed: null, payload: { reply_to: 1, segment: 1, leg: 1 } }),
      storedTurn({ id: 'p1', seq: 3, speaker: 'writer', kind: 'riff_pitch', text: 'Cold open.', addressed: null, payload: { label: 'Cold open', reply_to: 1, segment: 1, state: 'pending' } }),
      storedTurn({ id: 'steer', seq: 4, speaker: 'author', text: 'Push the other way.', payload: { riff_steer: { root: 1 }, request: { mode: 'riff', segment: 2, reply_to: 1 } } }),
      storedTurn({ id: 'l2', seq: 5, speaker: 'editor', kind: 'riff', text: 'Colder still.', addressed: null, payload: { reply_to: 1, segment: 2, leg: 1 } }),
      storedTurn({ id: 'p2', seq: 6, speaker: 'writer', kind: 'riff_pitch', text: 'Ring twice.', addressed: null, payload: { label: 'Two rings', reply_to: 1, segment: 2, state: 'pending' } }),
    ];
    listMock.mockResolvedValue(thread);
    renderPane();
    await screen.findByText('Push the other way.');

    const groups = screen.getAllByTestId('bp-riff-group');
    expect(groups).toHaveLength(2);
    expect(groups[0]).toHaveAttribute('data-segment', '1');
    expect(groups[1]).toHaveAttribute('data-segment', '2');
    // segment-1 legs live in block 1, segment-2 legs in block 2 (no cross-bleed)
    expect(within(groups[0]).getByText(/Open colder/)).toBeInTheDocument();
    expect(within(groups[1]).getByText(/Colder still/)).toBeInTheDocument();
    expect(within(groups[0]).queryByText(/Colder still/)).toBeNull();
    // causal order: the segment-2 block renders AFTER the steer that caused it
    const steerMsg = screen.getByText('Push the other way.').closest('[data-testid="bp-msg"]')!;
    expect(steerMsg.compareDocumentPosition(groups[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // …and the segment-1 block renders BEFORE the steer turn
    expect(steerMsg.compareDocumentPosition(groups[0]) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  });
});

describe('TablePane — conversation find (Task 13, DM4/DM5)', () => {
  const catTurns = [
    storedTurn({ id: 's1', seq: 1, speaker: 'author', text: 'the cat sat' }),
    storedTurn({ id: 's2', seq: 2, speaker: 'editor', text: 'a cat and a cat' }),
  ];

  it('opens the find bar, pages the whole thread, and counts matches over all turns', async () => {
    listMock.mockResolvedValue(catTurns);
    const paneRef = createRef<TablePaneHandle>();
    renderPane({ paneRef });
    await screen.findByText('the cat sat');

    listMock.mockClear();
    act(() => paneRef.current!.openSearch());
    await screen.findByTestId('bp-search-bar');
    // The whole thread is (re)paged on open so an un-scrolled older match counts.
    await waitFor(() => expect(listMock).toHaveBeenCalledWith('p1'));

    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'cat' } });
    await waitFor(() =>
      expect(screen.getByTestId('bp-search-tally')).toHaveTextContent('1 of 3'),
    );
  });

  it('shows the "searching the whole conversation…" loading state while paging', async () => {
    listMock.mockResolvedValueOnce(catTurns); // mount rehydrate
    const paneRef = createRef<TablePaneHandle>();
    renderPane({ paneRef });
    await screen.findByText('the cat sat');

    let resolveSearch!: (t: TableTurn[]) => void;
    listMock.mockReturnValueOnce(new Promise((r) => { resolveSearch = r; }));
    act(() => paneRef.current!.openSearch());
    expect(await screen.findByTestId('bp-search-loading')).toHaveTextContent(
      /searching the whole conversation/i,
    );
    await act(async () => {
      resolveSearch(catTurns);
    });
    await waitFor(() => expect(screen.queryByTestId('bp-search-loading')).toBeNull());
  });

  it('shows a fetch-failure error with a working Retry', async () => {
    listMock.mockResolvedValueOnce(catTurns); // mount rehydrate
    const paneRef = createRef<TablePaneHandle>();
    renderPane({ paneRef });
    await screen.findByText('the cat sat');

    listMock.mockRejectedValueOnce(new ManuscriptApiError(0, 'offline'));
    act(() => paneRef.current!.openSearch());
    const err = await screen.findByTestId('bp-search-error');
    expect(err).toHaveTextContent(/offline/i);

    listMock.mockResolvedValueOnce(catTurns);
    fireEvent.click(screen.getByTestId('bp-search-retry'));
    await waitFor(() => expect(screen.queryByTestId('bp-search-error')).toBeNull());
  });
});

describe('TablePane — clear the conversation (GW3.6 slice 3)', () => {
  it('confirms, hard-clears the thread, and shows the empty state', async () => {
    listMock.mockResolvedValue([storedTurn({ text: 'a stored line' })]);
    clearMock.mockResolvedValue({ deleted: 1 });
    renderPane();
    await screen.findByText(/a stored line/);

    // Clear → a confirm card (two-step, because it's a hard delete).
    fireEvent.click(screen.getByTestId('bp-table-clear-btn'));
    expect(screen.getByTestId('bp-clear-confirm')).toBeInTheDocument();

    // Confirm → the endpoint is hit and the thread resets to empty.
    fireEvent.click(screen.getByTestId('bp-clear-confirm-yes'));
    await waitFor(() => expect(clearMock).toHaveBeenCalledWith('p1'));
    expect(await screen.findByTestId('bp-empty-table')).toBeInTheDocument();
    expect(screen.queryByText(/a stored line/)).toBeNull();
  });

  it('Cancel dismisses the confirm without clearing', async () => {
    listMock.mockResolvedValue([storedTurn({ text: 'a stored line' })]);
    renderPane();
    await screen.findByText(/a stored line/);

    fireEvent.click(screen.getByTestId('bp-table-clear-btn'));
    fireEvent.click(screen.getByTestId('bp-clear-confirm-no'));
    expect(screen.queryByTestId('bp-clear-confirm')).toBeNull();
    expect(clearMock).not.toHaveBeenCalled();
    expect(screen.getByText(/a stored line/)).toBeInTheDocument();
  });

  it('renders no Clear control when the conversation is empty (no dead control)', async () => {
    listMock.mockResolvedValue([]);
    renderPane();
    await screen.findByTestId('bp-empty-table');
    expect(screen.queryByTestId('bp-table-clear-btn')).toBeNull();
  });

  it('clearing after a stalled reply also dismisses the retry banner (no dangling control after wipe)', async () => {
    // A riff thread with a pending pitch, whose Take draft-job fails to start
    // (null job_id) — this arms the "reply couldn't start" stalled retry banner.
    listMock.mockResolvedValue([
      storedTurn({ id: 'root', seq: 1, speaker: 'author', text: 'Kick this around.', payload: { request: { mode: 'riff' } } }),
      storedTurn({ id: 'l1', seq: 2, speaker: 'editor', kind: 'riff', text: 'It could open colder.', addressed: null, payload: { reply_to: 1, segment: 1, leg: 1 } }),
      storedTurn({ id: 'l2', seq: 3, speaker: 'writer', kind: 'riff', text: 'Agreed.', addressed: null, payload: { reply_to: 1, segment: 1, leg: 2 } }),
      storedTurn({ id: 'p1', seq: 4, speaker: 'writer', kind: 'riff_pitch', text: 'Open on the phone already ringing.', addressed: null, payload: { label: 'Cold open', reply_to: 1, segment: 1, state: 'pending' } }),
    ]);
    takeMock.mockResolvedValue({ job_id: null, turn_seq: 4 });
    clearMock.mockResolvedValue({ deleted: 4 });
    renderPane();
    await screen.findByText('Kick this around.');

    // Arm the stalled retry banner.
    fireEvent.click(screen.getByTestId('bp-pitch-take'));
    await screen.findByTestId('bp-table-stalled');

    // Hard-clear the conversation.
    fireEvent.click(screen.getByTestId('bp-table-clear-btn'));
    fireEvent.click(screen.getByTestId('bp-clear-confirm-yes'));
    await waitFor(() => expect(clearMock).toHaveBeenCalledWith('p1'));

    // Resets to empty AND the stalled retry banner is gone — not dangling under the wipe.
    expect(await screen.findByTestId('bp-empty-table')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-table-stalled')).toBeNull();
  });
});
