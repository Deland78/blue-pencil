/**
 * ContinuityDoc (GW3 Phase 1, Task 5 — fix round) — the continuity read on paper.
 *
 * Real data source (verified against the backend): continuity reports persist
 * ONLY on `story.expand` job results (story_expand.py writes
 * result["continuity"]). The doc fetches `listJobs(projectId)`, takes the
 * NEWEST successfully-finished expand job carrying a continuity report, and
 * renders it as repaired / still-open / your-call sections, each row a stable
 * data-pid. Plus empty/loading/error.
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { ContinuityDoc } from './ContinuityDoc';
import { ManuscriptApiError, type ContinuityReport, type Job } from '../api';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return { ...actual, listJobs: vi.fn() };
});
const listJobs = vi.mocked(api.listJobs);

const REPORT: ContinuityReport = {
  facts_checked: 12,
  flags: [
    { fact_id: 'f3', fact_text: 'The relay takes 72 hours.', draft_quote: 'it collapsed in an afternoon', explanation: 'Draft contradicts the relay timing.', severity: 'must' },
  ],
  repairs_applied: ['Corrected the ferry name to match canon.'],
  ambiguous: [
    { fact_id: 'f5', fact_text: 'Mina has a daughter in Vancouver.', draft_quote: 'the photograph', explanation: 'Could be the daughter — your call.', severity: 'should' },
  ],
};

function expandJob(over: Partial<Job> = {}): Job {
  return {
    id: 'j-exp-1',
    type: 'story.expand',
    project_id: 'p1',
    status: 'done',
    created_at: '2026-07-10T12:00:00.000Z',
    result: { beat_id: 'b1', block_ids: ['x'], draft_pre_gate: 'd', text: 't', continuity: REPORT, context: { canon_fact_ids: [], voice_anchor_ids: [], beat_id: 'b1' } },
    ...over,
  };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ContinuityDoc — reads story.expand job results', () => {
  it('renders the NEWEST done expand job’s report grouped repaired / still-open / your-call with data-pids', async () => {
    const older: Job = expandJob({
      id: 'j-exp-0',
      created_at: '2026-07-09T12:00:00.000Z',
      result: { beat_id: 'b0', block_ids: [], draft_pre_gate: '', text: '', continuity: { facts_checked: 1, flags: [], repairs_applied: ['STALE OLDER REPAIR'], ambiguous: [] }, context: { canon_fact_ids: [], voice_anchor_ids: [], beat_id: 'b0' } },
    });
    // A review job and a FAILED expand job must both be ignored.
    const reviewJob: Job = { id: 'j-r', type: 'review', project_id: 'p1', status: 'done', created_at: '2026-07-11T09:00:00.000Z', result: {} };
    const failedExpand = expandJob({ id: 'j-exp-bad', status: 'failed', created_at: '2026-07-11T08:00:00.000Z' });
    listJobs.mockResolvedValue([reviewJob, failedExpand, expandJob(), older]);

    const { container } = render(<ContinuityDoc projectId="p1" />);
    expect(await screen.findByText(/12 facts checked/i)).toBeInTheDocument();
    // Fetches with the server-side filters (newest done expand only) — the
    // client-side sort/filter in latestReport is the correctness fallback.
    expect(listJobs).toHaveBeenCalledWith('p1', {
      jobType: 'story.expand',
      status: 'done',
      limit: 1,
    });
    const repair = container.querySelector('[data-pid="repair-0"]');
    expect(repair).toHaveTextContent(/ferry name/i);
    expect(repair).toHaveAttribute('data-doc', 'continuity');
    const flag = container.querySelector('[data-pid="flag-f3"]');
    expect(flag).toHaveTextContent(/contradicts the relay/i);
    const amb = container.querySelector('[data-pid="ambiguous-f5"]');
    expect(amb).toHaveTextContent(/your call/i);
    // The newest report won — the older run's rows are not on the page.
    expect(screen.queryByText(/STALE OLDER REPAIR/)).toBeNull();
  });

  it('shows the empty state when no expand job carries a continuity report', async () => {
    listJobs.mockResolvedValue([
      { id: 'j-r', type: 'review', project_id: 'p1', status: 'done', result: {} },
      // An expand job whose result is malformed (no continuity) is skipped too.
      expandJob({ id: 'j-exp-m', result: { text: 'no report here' } }),
    ]);
    render(<ContinuityDoc projectId="p1" />);
    expect(await screen.findByTestId('bp-continuity-empty')).toHaveTextContent(/Nothing to check yet/i);
  });

  it('shows the empty state when there are no jobs at all', async () => {
    listJobs.mockResolvedValue([]);
    render(<ContinuityDoc projectId="p1" />);
    expect(await screen.findByTestId('bp-continuity-empty')).toBeInTheDocument();
  });

  it('shows a loading skeleton then an honest error', async () => {
    listJobs.mockRejectedValue(new ManuscriptApiError(500, 'jobs down'));
    render(<ContinuityDoc projectId="p1" />);
    expect(screen.getByTestId('bp-continuity-loading')).toBeInTheDocument();
    expect(await screen.findByTestId('bp-continuity-error')).toHaveTextContent(/jobs down/);
  });
});
