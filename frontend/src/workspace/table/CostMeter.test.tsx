import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

import { CostMeter } from './CostMeter';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return { ...actual, getTableCost: vi.fn() };
});

const costMock = api.getTableCost as unknown as ReturnType<typeof vi.fn>;

beforeEach(() => {
  costMock.mockReset();
});

describe('CostMeter — the session cost meter', () => {
  it('renders the running spend from getTableCost, formatted as money', async () => {
    costMock.mockResolvedValue({ total_usd: 0.0413, ai_calls: 3 });
    render(<CostMeter projectId="p1" />);
    expect(costMock).toHaveBeenCalledWith('p1');
    expect(await screen.findByText('$0.0413')).toBeInTheDocument();
  });

  it("reads '—' while the FIRST fetch is in flight (never a fabricated $0.00)", () => {
    // A pending fetch that never resolves in this tick.
    costMock.mockReturnValue(new Promise(() => {}));
    render(<CostMeter projectId="p1" />);
    // No figure known yet → em-dash, NOT $0.00.
    expect(screen.getByText('—')).toBeInTheDocument();
    expect(screen.queryByText('$0.00')).toBeNull();
  });

  it("reads '—' when the FIRST fetch fails (no fabricated $0.00 on error)", async () => {
    costMock.mockRejectedValue(new Error('offline'));
    render(<CostMeter projectId="p1" />);
    await waitFor(() => expect(costMock).toHaveBeenCalledTimes(1));
    expect(screen.getByText('—')).toBeInTheDocument();
    expect(screen.queryByText('$0.00')).toBeNull();
  });

  it('shows an honest $0.00 only once a fetch SUCCEEDS with zero spend', async () => {
    costMock.mockResolvedValue({ total_usd: 0, ai_calls: 0 });
    render(<CostMeter projectId="p1" />);
    expect(await screen.findByText('$0.00')).toBeInTheDocument();
  });

  it('refetches when refreshSignal changes — event-driven, never polled', async () => {
    costMock.mockResolvedValue({ total_usd: 0.01, ai_calls: 1 });
    const { rerender } = render(<CostMeter projectId="p1" refreshSignal={0} />);
    await waitFor(() => expect(costMock).toHaveBeenCalledTimes(1));

    // A settled turn bumps the signal → exactly one more fetch.
    rerender(<CostMeter projectId="p1" refreshSignal={1} />);
    await waitFor(() => expect(costMock).toHaveBeenCalledTimes(2));

    // No polling: with no further signal change, time passing adds no fetches.
    await new Promise((r) => setTimeout(r, 30));
    expect(costMock).toHaveBeenCalledTimes(2);
  });

  it('a FAILED-job refresh (bumped signal) still refetches — a failed leg bills', async () => {
    costMock.mockResolvedValueOnce({ total_usd: 0.02, ai_calls: 1 });
    const { rerender } = render(<CostMeter projectId="p1" refreshSignal={0} />);
    expect(await screen.findByText('$0.0200')).toBeInTheDocument();

    // The stream FAILED (still billed) → the parent bumps the same signal path.
    costMock.mockResolvedValueOnce({ total_usd: 0.05, ai_calls: 2 });
    rerender(<CostMeter projectId="p1" refreshSignal={1} />);
    expect(await screen.findByText('$0.0500')).toBeInTheDocument();
  });

  it('keeps the last known figure when a REFRESH fails (after a good fetch)', async () => {
    costMock.mockResolvedValueOnce({ total_usd: 0.0413, ai_calls: 3 });
    const { rerender } = render(<CostMeter projectId="p1" refreshSignal={0} />);
    expect(await screen.findByText('$0.0413')).toBeInTheDocument();

    costMock.mockRejectedValueOnce(new Error('offline'));
    rerender(<CostMeter projectId="p1" refreshSignal={1} />);
    // Still the last good value, not a blank — a refresh failure isn't the first.
    await waitFor(() => expect(costMock).toHaveBeenCalledTimes(2));
    expect(screen.getByText('$0.0413')).toBeInTheDocument();
  });

  it("resets to '—' on a project switch (never shows project A's spend for B)", async () => {
    costMock.mockResolvedValueOnce({ total_usd: 0.0413, ai_calls: 3 });
    const { rerender } = render(<CostMeter projectId="p1" />);
    expect(await screen.findByText('$0.0413')).toBeInTheDocument();

    // Switch to a project whose fetch hasn't resolved: the old figure must clear.
    costMock.mockReturnValueOnce(new Promise(() => {}));
    rerender(<CostMeter projectId="p2" />);
    expect(screen.getByText('—')).toBeInTheDocument();
    expect(screen.queryByText('$0.0413')).toBeNull();
  });
});
