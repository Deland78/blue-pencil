/**
 * Task 6 review fixes — JobTray SSE lifecycle.
 *
 * jsdom has no EventSource, so a FakeEventSource is stubbed in to drive the
 * stream branch. These tests pin the lifecycle rules:
 *  1. streams open ONLY for the jobs actually rendered (first 5) — C1
 *  2. a terminal status event closes and forgets the stream
 *  3. unmount closes every open stream
 *  4. onerror does a one-shot GET /jobs/{id} snapshot reconcile — I1
 *  5. a stale running job (>30 min old) gets no stream at all — C1
 *  6. if the reconcile snapshot also fails, the state reads "connection lost"
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, act, waitFor, fireEvent } from '@testing-library/react';
import { JobTray } from '../JobTray';
import type { Job } from '../api';

// ---------------------------------------------------------------------------
// FakeEventSource
// ---------------------------------------------------------------------------

type Listener = (ev: MessageEvent) => void;

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  url: string;
  closed = false;
  onerror: (() => void) | null = null;
  private listeners: Record<string, Listener[]> = {};

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  addEventListener(kind: string, cb: Listener) {
    (this.listeners[kind] ??= []).push(cb);
  }

  close() {
    this.closed = true;
  }

  emit(kind: string, data: unknown) {
    (this.listeners[kind] ?? []).forEach((cb) =>
      cb({ data: JSON.stringify(data) } as MessageEvent),
    );
  }

  fail() {
    this.onerror?.();
  }
}

// ---------------------------------------------------------------------------
// fetch mock: /jobs?project_id= -> list; /jobs/{id} -> snapshot
// ---------------------------------------------------------------------------

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

let jobList: Job[] = [];
/** Per-job snapshot responses for GET /jobs/{id}; a value of 'reject' fails the fetch. */
let snapshots: Record<string, Job | 'reject'> = {};
/** Response for POST /jobs/{id}/cancel; 'reject' fails the request. */
let cancelResult: Job | 'reject' = 'reject';

function makeJob(over: Partial<Job> = {}): Job {
  return {
    id: 'j1',
    type: 'concept.review',
    project_id: 'p1',
    status: 'running',
    created_at: new Date().toISOString(),
    ...over,
  };
}

beforeEach(() => {
  FakeEventSource.instances = [];
  jobList = [];
  snapshots = {};
  vi.stubGlobal('EventSource', FakeEventSource);
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/jobs?project_id=')) return Promise.resolve(jsonResponse(jobList));
      if (url.endsWith('/cancel')) {
        return cancelResult === 'reject'
          ? Promise.reject(new TypeError('network down'))
          : Promise.resolve(jsonResponse(cancelResult));
      }
      const single = url.match(/\/jobs\/([^/?]+)$/);
      if (single) {
        const snap = snapshots[single[1]];
        if (snap === 'reject') return Promise.reject(new TypeError('network down'));
        return Promise.resolve(jsonResponse(snap ?? makeJob({ id: single[1] })));
      }
      return Promise.resolve(jsonResponse({}));
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function renderTray() {
  render(<JobTray projectId="p1" />);
  await screen.findByTestId('bp-job-tray');
}

// ---------------------------------------------------------------------------

describe('JobTray SSE lifecycle', () => {
  it('opens streams only for the rendered jobs (first 5), not the whole list', async () => {
    jobList = Array.from({ length: 7 }, (_, i) => makeJob({ id: `j${i + 1}` }));
    await renderTray();

    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0));
    expect(FakeEventSource.instances).toHaveLength(5);
    const streamed = FakeEventSource.instances.map((es) => es.url);
    for (const id of ['j1', 'j2', 'j3', 'j4', 'j5']) {
      expect(streamed.some((u) => u.includes(`/jobs/${id}/events`))).toBe(true);
    }
  });

  it('closes the stream and auto-clears the card when a success event arrives', async () => {
    jobList = [makeJob({ id: 'j1', type: 'review' })];
    // Pin the terminal-reconcile snapshot so the one-shot GET after the status
    // event returns a DONE job (not the default 'running' fixture).
    snapshots.j1 = makeJob({ id: 'j1', type: 'review', status: 'done' });
    await renderTray();
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));

    const es = FakeEventSource.instances[0];
    act(() => es.emit('status', { status: 'done' }));

    expect(es.closed).toBe(true);
    // A succeeded job auto-clears from the tray — its result already landed in
    // the workspace, so a lingering "done" card is noise (quiet when idle).
    await waitFor(() => expect(screen.queryByText('review')).toBeNull());
    // No replacement stream is opened for the now-terminal job.
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
  });

  it('shows in-progress + failed jobs but not resolved (done/canceled) ones', async () => {
    jobList = [
      makeJob({ id: 'jrun', type: 'review', status: 'running' }),
      makeJob({ id: 'jfail', type: 'review.fix', status: 'failed', error: 'boom' }),
      makeJob({ id: 'jdone', type: 'review.fix', status: 'done' }),
      makeJob({ id: 'jcancel', type: 'review', status: 'canceled' }),
    ];
    await renderTray();

    expect(screen.getByText('working')).toBeInTheDocument();   // the running one
    expect(screen.getByText('failed')).toBeInTheDocument();     // the failed one
    // Resolved-success jobs are not surfaced — no pile-up of "done" cards.
    expect(screen.queryByText('done')).toBeNull();
    expect(screen.queryByText('canceled')).toBeNull();
  });

  it('starts collapsed as a pill and expands/collapses on toggle click', async () => {
    jobList = [makeJob({ id: 'j1', type: 'review', status: 'running' })];
    await renderTray();

    const toggle = screen.getByTestId('bp-tray-toggle');
    // Collapsed by default — an unobtrusive pill with a count summary.
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveTextContent('1 job');
    expect(screen.getByTestId('bp-tray-panel')).toHaveClass('bp-collapsed');

    fireEvent.click(toggle); // expand
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('bp-tray-panel')).not.toHaveClass('bp-collapsed');

    fireEvent.click(toggle); // collapse again
    expect(screen.getByTestId('bp-tray-panel')).toHaveClass('bp-collapsed');
  });

  it('renders a job with a missing type without crashing (defensive label)', async () => {
    // A malformed/legacy job doc can lack `type`; the tray must not throw
    // `Cannot read properties of undefined (reading 'replace')` and blank out.
    jobList = [makeJob({ id: 'jx', status: 'running', type: undefined as unknown as string })];
    await renderTray();
    expect(screen.getByTestId('bp-job-tray')).toBeInTheDocument();
    expect(screen.getByText('background job')).toBeInTheDocument();
  });

  it('dismisses a card when its × is clicked', async () => {
    jobList = [makeJob({ id: 'jfail', type: 'review', status: 'failed', error: 'boom' })];
    await renderTray();
    expect(screen.getByText('failed')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('bp-jdismiss-jfail'));

    await waitFor(() => expect(screen.queryByText('failed')).toBeNull());
  });

  it('collapsed pill carries a non-hue status word when a job failed (CVD-safe)', async () => {
    jobList = [makeJob({ id: 'jfail', type: 'review', status: 'failed', error: 'boom' })];
    await renderTray();
    const toggle = screen.getByTestId('bp-tray-toggle');
    // The status must not ride on the dot's hue alone — a redundant word is shown
    // and threaded into the aria-label (the dot is aria-hidden).
    expect(toggle).toHaveTextContent('attention');
    expect(toggle.getAttribute('aria-label')).toContain('attention');
  });

  it('closes every open stream on unmount', async () => {
    jobList = [makeJob({ id: 'j1' }), makeJob({ id: 'j2' })];
    const { unmount } = render(<JobTray projectId="p1" />);
    await screen.findByTestId('bp-job-tray');
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(2));

    unmount();
    FakeEventSource.instances.forEach((es) => expect(es.closed).toBe(true));
  });

  it('reconciles via a one-shot job snapshot when the stream errors', async () => {
    jobList = [makeJob({ id: 'j1' })];
    snapshots.j1 = makeJob({ id: 'j1', status: 'failed', error: 'boom' });
    await renderTray();
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));

    const es = FakeEventSource.instances[0];
    act(() => es.fail());

    // Snapshot status + error text land in the tray; no eternal spinner.
    expect(await screen.findByText('failed')).toBeInTheDocument();
    expect(screen.getByText('boom')).toBeInTheDocument();
    expect(es.closed).toBe(true);
    // And the dead stream is never reopened.
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
  });

  it('opens no stream for a stale running job and says so', async () => {
    const twoHoursAgo = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    jobList = [makeJob({ id: 'j1', created_at: twoHoursAgo, started_at: twoHoursAgo })];
    await renderTray();

    expect(await screen.findByText('stale — status unknown')).toBeInTheDocument();
    expect(FakeEventSource.instances).toHaveLength(0);
  });

  it('reads "running (live view lost)" when the stream drops but the job is still running', async () => {
    // Stream errors → one-shot reconcile succeeds but the job is STILL running.
    // We no longer watch it live (never re-streamed), so the tray must not claim
    // "working" as if it were a live stream.
    jobList = [makeJob({ id: 'j1' })];
    snapshots.j1 = makeJob({ id: 'j1', status: 'running' });
    await renderTray();
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));

    act(() => FakeEventSource.instances[0].fail());

    expect(await screen.findByText('running (live view lost)')).toBeInTheDocument();
    expect(screen.queryByText('working')).toBeNull();
    // And the dead stream is never reopened.
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
  });

  it('auto-clears an orphaned-marked failed job; a genuine failure persists with its reason', async () => {
    jobList = [
      makeJob({
        id: 'g',
        type: 'review',
        status: 'failed',
        error: 'orphaned: its worker thread vanished (server restart?)',
      }),
      makeJob({
        id: 'f',
        type: 'review',
        status: 'failed',
        error: 'The AI service is unavailable — try again.',
      }),
    ];
    render(<JobTray projectId="p1" />);
    // The genuine failure stays with its reason line.
    expect(await screen.findByText(/AI service is unavailable/)).toBeInTheDocument();
    // The orphaned ghost neither renders its card nor its reason.
    expect(screen.queryByText(/orphaned/)).toBeNull();
  });

  it('renders nothing (or an empty tray) when the only job is an orphaned ghost', async () => {
    jobList = [
      makeJob({
        id: 'g',
        type: 'review',
        status: 'failed',
        error: 'orphaned: its worker thread vanished (server restart?)',
      }),
    ];
    render(<JobTray projectId="p1" />);
    // Give the mount fetch + effects a chance to run, then assert the tray is quiet.
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByTestId('bp-job-tray')).toBeNull();
    expect(screen.queryByText(/orphaned/)).toBeNull();
    expect(FakeEventSource.instances).toHaveLength(0);
  });

  it('reads "connection lost" when the reconcile snapshot also fails', async () => {
    jobList = [makeJob({ id: 'j1' })];
    snapshots.j1 = 'reject';
    await renderTray();
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));

    act(() => FakeEventSource.instances[0].fail());

    expect(await screen.findByText('connection lost')).toBeInTheDocument();
    expect(screen.queryByText('working')).toBeNull();
  });
});

describe('JobTray cancel', () => {
  it('shows canceling, then clears the card when the job reports canceled', async () => {
    jobList = [makeJob()];
    snapshots = { j1: makeJob({ status: 'canceled' }) };
    cancelResult = makeJob({ cancel_requested: true });
    await renderTray();

    fireEvent.click(screen.getByTestId('bp-jcancel-j1'));
    expect(screen.getByText('canceling…')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-jcancel-j1')).toBeNull();
    expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining('/jobs/j1/cancel'),
      expect.objectContaining({ method: 'POST' }),
    );

    act(() => FakeEventSource.instances[0].emit('status', { status: 'canceled' }));
    await waitFor(() => expect(screen.queryByTestId('bp-job-tray')).toBeNull());
  });

  it('clears the card when the job had already finished', async () => {
    jobList = [makeJob()];
    cancelResult = makeJob({ status: 'done' });
    await renderTray();
    fireEvent.click(screen.getByTestId('bp-jcancel-j1'));
    await waitFor(() => expect(screen.queryByTestId('bp-job-tray')).toBeNull());
  });

  it('says so and offers Cancel again when the request fails', async () => {
    jobList = [makeJob()];
    cancelResult = 'reject';
    await renderTray();
    fireEvent.click(screen.getByTestId('bp-jcancel-j1'));
    expect(await screen.findByText(/Couldn't cancel/)).toBeInTheDocument();
    expect(screen.getByTestId('bp-jcancel-j1')).toBeInTheDocument();
  });

  it('offers no Cancel on a job that already failed', async () => {
    jobList = [makeJob({ status: 'failed', error: 'timed out' })];
    await renderTray();
    expect(screen.queryByTestId('bp-jcancel-j1')).toBeNull();
  });
});
