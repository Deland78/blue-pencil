/**
 * LedgerPanel (Phase 5, DM1/DM3/DM4) — the Trace Ledger: filtered metadata rows
 * with an Effort column, output/prompt search + snippet, and a good/bad label +
 * category + feedback editor in the expanded row (saved via PATCH). Export
 * downloads jsonl as a Blob (never JSON-parsed).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { LedgerPanel } from '../LedgerPanel';
import type { LedgerEntryMeta, LedgerEntryFull } from '../../workspace/api';

vi.mock('../../workspace/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../workspace/api')>();
  return {
    ...actual,
    listLedger: vi.fn(),
    getLedgerEntry: vi.fn(),
    exportLedger: vi.fn(),
    listLedgerCategories: vi.fn(),
    addLedgerCategory: vi.fn(),
    patchLedgerLabel: vi.fn(),
  };
});

import * as api from '../../workspace/api';

function makeRow(over: Partial<LedgerEntryMeta> = {}): LedgerEntryMeta {
  return {
    id: 'e1',
    ts: '2026-07-05T10:00:00+00:00',
    workflow: 'review.letter',
    provider: 'anthropic',
    model: 'claude-opus-4-8',
    project_id: 'p1',
    job_id: 'job1',
    input_tokens: 1200,
    output_tokens: 340,
    cost_usd: 0.12,
    duration_ms: 4200,
    is_error: false,
    outcome: 'accepted',
    effort: 'high',
    label: null,
    category: null,
    ...over,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.listLedger).mockResolvedValue({
    entries: [makeRow()],
    total: 1,
    page: 1,
    limit: 50,
  });
  vi.mocked(api.listLedgerCategories).mockResolvedValue({
    categories: ['voice', 'structure_tension', 'character'],
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('LedgerPanel', () => {
  it('renders the Trace Ledger heading and an Effort column', async () => {
    render(<LedgerPanel />);
    expect(screen.getByRole('heading', { name: /Trace Ledger/i })).toBeInTheDocument();
    await screen.findByTestId('bp-ledger-row-e1');
    expect(screen.getByText('Effort')).toBeInTheDocument(); // header cell
    expect(screen.getByText('high')).toBeInTheDocument(); // the row's effort value
  });

  it('renders a Cache (r/w) column with the row cache tokens', async () => {
    vi.mocked(api.listLedger).mockResolvedValue({
      entries: [makeRow({ cache_read_tokens: 1200, cache_write_tokens: 800 })],
      total: 1,
      page: 1,
      limit: 50,
    });
    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');
    expect(screen.getByText('Cache (r/w)')).toBeInTheDocument(); // header cell
    expect(screen.getByText('1,200 / 800')).toBeInTheDocument(); // the row's cache value
  });

  it('renders distinct In and Out token columns (and keeps the cache column)', async () => {
    vi.mocked(api.listLedger).mockResolvedValue({
      entries: [
        makeRow({ input_tokens: 1200, output_tokens: 340, cache_read_tokens: 9, cache_write_tokens: 1 }),
      ],
      total: 1,
      page: 1,
      limit: 50,
    });
    render(<LedgerPanel />);
    const r = await screen.findByTestId('bp-ledger-row-e1');
    expect(within(r).getByTestId('bp-ledger-in')).toHaveTextContent('1,200');
    expect(within(r).getByTestId('bp-ledger-out')).toHaveTextContent('340');
    expect(within(r).queryByText('1,200 / 340')).toBeNull(); // combined cell gone
    expect(screen.getByText(/cache/i)).toBeInTheDocument(); // cache column intact
  });

  it('clicking the Cost header sorts server-side desc, resets to page 1, toggles to asc', async () => {
    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    fireEvent.click(screen.getByTestId('bp-ledger-sort-cost'));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 1, 50, {
        by: 'cost',
        dir: 'desc',
      }),
    );
    expect(screen.getByTestId('bp-ledger-sort-cost')).toHaveTextContent('▼');

    fireEvent.click(screen.getByTestId('bp-ledger-sort-cost'));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 1, 50, {
        by: 'cost',
        dir: 'asc',
      }),
    );
    expect(screen.getByTestId('bp-ledger-sort-cost')).toHaveTextContent('▲');
  });

  it('When is the active descending column by default and is sortable (F19)', async () => {
    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    // Default state: `sort` is null but the effective order IS ts-desc, so the
    // "When" header renders as the ACTIVE descending column (▼ + aria-sort) so
    // the writer can see the current primary sort. (Query fresh each time — a
    // load swaps the table for a skeleton and remounts the header row.)
    expect(screen.getByTestId('bp-ledger-sort-when')).toHaveTextContent('▼');
    expect(screen.getByTestId('bp-ledger-sort-when')).toHaveAttribute('aria-sort', 'descending');
    // Only ONE column is active in the default state — In/Out/Cost are inert.
    expect(screen.getByTestId('bp-ledger-sort-cost')).toHaveAttribute('aria-sort', 'none');

    // Click Cost (a non-ts column): When is no longer the active column.
    fireEvent.click(screen.getByTestId('bp-ledger-sort-cost'));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 1, 50, {
        by: 'cost',
        dir: 'desc',
      }),
    );
    await waitFor(() =>
      expect(screen.getByTestId('bp-ledger-sort-when')).toHaveAttribute('aria-sort', 'none'),
    );

    // Click When: it becomes the explicit sort, desc-first like every column
    // (the shown default is already ts-desc, so the first click stays desc).
    fireEvent.click(screen.getByTestId('bp-ledger-sort-when'));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 1, 50, {
        by: 'ts',
        dir: 'desc',
      }),
    );
    await waitFor(() =>
      expect(screen.getByTestId('bp-ledger-sort-when')).toHaveTextContent('▼'),
    );
    expect(screen.getByTestId('bp-ledger-sort-when')).toHaveAttribute('aria-sort', 'descending');
    // Cost is no longer active — one column at a time.
    expect(screen.getByTestId('bp-ledger-sort-cost')).toHaveAttribute('aria-sort', 'none');
  });

  it('In and Out headers sort input/output the same way', async () => {
    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    fireEvent.click(screen.getByTestId('bp-ledger-sort-in'));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 1, 50, {
        by: 'input',
        dir: 'desc',
      }),
    );

    fireEvent.click(screen.getByTestId('bp-ledger-sort-out'));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 1, 50, {
        by: 'output',
        dir: 'desc',
      }),
    );
  });

  it('sort survives pagination (page 2 refetches with the same sort)', async () => {
    vi.mocked(api.listLedger).mockResolvedValue({
      entries: [makeRow()],
      total: 100, // two pages at limit 50 → the Older → button is live
      page: 1,
      limit: 50,
    });
    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    fireEvent.click(screen.getByTestId('bp-ledger-sort-cost'));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 1, 50, {
        by: 'cost',
        dir: 'desc',
      }),
    );

    fireEvent.click(screen.getByRole('button', { name: /Older/i }));
    await waitFor(() =>
      expect(api.listLedger).toHaveBeenLastCalledWith(expect.anything(), 2, 50, {
        by: 'cost',
        dir: 'desc',
      }),
    );
  });

  it('workflow options are current and outcome has unlabeled', async () => {
    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');
    const wf = screen.getByTestId('bp-ledger-filter-workflow');
    expect(within(wf).queryByText('review.discuss')).toBeNull();
    expect(within(wf).queryByText('jazz.writer')).toBeNull();
    expect(within(wf).getByText('table.editor')).toBeInTheDocument();
    expect(within(wf).getByText('table.categorize')).toBeInTheDocument();
    const oc = screen.getByTestId('bp-ledger-filter-outcome');
    expect(within(oc).getByText('unlabeled')).toBeInTheDocument();
  });

  it('filters and expands a row', async () => {
    const full: LedgerEntryFull = {
      ...makeRow(),
      prompt: 'THE FULL PROMPT TEXT',
      system_prompt: 'a system prompt',
      output: 'THE FULL OUTPUT TEXT',
    };
    vi.mocked(api.getLedgerEntry).mockResolvedValue(full);

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    fireEvent.change(screen.getByTestId('bp-ledger-filter-workflow'), {
      target: { value: 'review.letter' },
    });
    fireEvent.click(screen.getByTestId('bp-ledger-apply'));
    await waitFor(() => {
      const lastCall = vi.mocked(api.listLedger).mock.calls.at(-1);
      expect(lastCall?.[0]).toMatchObject({ workflow: 'review.letter' });
    });

    fireEvent.click(screen.getByTestId('bp-ledger-row-e1'));
    await waitFor(() => expect(api.getLedgerEntry).toHaveBeenCalledWith('e1'));
    const detail = await screen.findByTestId('bp-ledger-detail-e1');
    expect(within(detail).getByText(/THE FULL PROMPT TEXT/)).toBeInTheDocument();
    expect(within(detail).getByText(/THE FULL OUTPUT TEXT/)).toBeInTheDocument();
  });

  it('label editor saves good/bad + category + feedback via PATCH', async () => {
    const full: LedgerEntryFull = {
      ...makeRow(),
      prompt: 'P',
      system_prompt: null,
      output: 'O',
      prompt_feedback: null,
      output_feedback: null,
    };
    vi.mocked(api.getLedgerEntry).mockResolvedValue(full);
    vi.mocked(api.patchLedgerLabel).mockResolvedValue({
      ...full,
      label: 'bad',
      category: 'voice',
      output_feedback: 'too purple',
    });

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');
    fireEvent.click(screen.getByTestId('bp-ledger-row-e1'));
    await screen.findByTestId('bp-ledger-annotate-e1');

    // the label toggles carry a text cue (not colour alone)
    expect(screen.getByTestId('bp-ledger-label-good-e1')).toHaveTextContent('Good');
    expect(screen.getByTestId('bp-ledger-label-bad-e1')).toHaveTextContent('Bad');

    fireEvent.click(screen.getByTestId('bp-ledger-label-bad-e1'));
    fireEvent.change(screen.getByTestId('bp-ledger-category-e1'), {
      target: { value: 'voice' },
    });
    fireEvent.change(screen.getByTestId('bp-ledger-outputfb-e1'), {
      target: { value: 'too purple' },
    });
    fireEvent.click(screen.getByTestId('bp-ledger-save-e1'));

    await waitFor(() =>
      expect(api.patchLedgerLabel).toHaveBeenCalledWith(
        'e1',
        expect.objectContaining({
          label: 'bad',
          category: 'voice',
          output_feedback: 'too purple',
        }),
      ),
    );
  });

  it('adds a category inline via addLedgerCategory', async () => {
    const full: LedgerEntryFull = { ...makeRow(), prompt: 'P', system_prompt: null, output: 'O' };
    vi.mocked(api.getLedgerEntry).mockResolvedValue(full);
    vi.mocked(api.addLedgerCategory).mockResolvedValue({
      categories: ['voice', 'structure_tension', 'character', 'pacing'],
    });

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');
    fireEvent.click(screen.getByTestId('bp-ledger-row-e1'));
    await screen.findByTestId('bp-ledger-annotate-e1');

    fireEvent.change(screen.getByTestId('bp-ledger-newcat-e1'), {
      target: { value: 'pacing' },
    });
    fireEvent.click(screen.getByTestId('bp-ledger-addcat-e1'));
    await waitFor(() => expect(api.addLedgerCategory).toHaveBeenCalledWith('pacing'));
  });

  it('selects the server-normalized category by diffing the returned set, not a client-side slug guess', async () => {
    // The name the writer types normalizes differently server-side than a naive
    // client `toLowerCase().split(/\s+/).join('_')` would guess (e.g. punctuation
    // stripped) — the selection must follow whatever the server actually added.
    const full: LedgerEntryFull = { ...makeRow(), prompt: 'P', system_prompt: null, output: 'O' };
    vi.mocked(api.getLedgerEntry).mockResolvedValue(full);
    vi.mocked(api.addLedgerCategory).mockResolvedValue({
      categories: ['voice', 'structure_tension', 'character', 'pacing_punch'],
    });

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');
    fireEvent.click(screen.getByTestId('bp-ledger-row-e1'));
    await screen.findByTestId('bp-ledger-annotate-e1');

    fireEvent.change(screen.getByTestId('bp-ledger-newcat-e1'), {
      target: { value: "pacing & punch!" },
    });
    fireEvent.click(screen.getByTestId('bp-ledger-addcat-e1'));
    await waitFor(() => expect(api.addLedgerCategory).toHaveBeenCalledWith('pacing & punch!'));

    const select = await screen.findByTestId('bp-ledger-category-e1') as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('pacing_punch'));
  });

  it('searches output text and shows a match snippet', async () => {
    vi.mocked(api.listLedger).mockResolvedValue({
      entries: [makeRow({ match_snippet: '…jumps over the brown fox and…' })],
      total: 1,
      page: 1,
      limit: 50,
    });

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    fireEvent.change(screen.getByTestId('bp-ledger-search'), {
      target: { value: 'brown fox' },
    });
    fireEvent.click(screen.getByTestId('bp-ledger-apply'));

    await waitFor(() => {
      const lastCall = vi.mocked(api.listLedger).mock.calls.at(-1);
      expect(lastCall?.[0]).toMatchObject({ output_q: 'brown fox' });
    });
    const snippet = await screen.findByTestId('bp-ledger-snippet-e1');
    expect(snippet).toHaveTextContent('brown fox');
  });

  it('a stale (out-of-order) load response does not overwrite a newer one', async () => {
    // Two deferred promises: A (the initial load) resolves AFTER B (triggered by
    // Apply), but B must win because it's the latest requested load.
    let resolveA!: (v: Awaited<ReturnType<typeof api.listLedger>>) => void;
    let resolveB!: (v: Awaited<ReturnType<typeof api.listLedger>>) => void;
    const pA = new Promise<Awaited<ReturnType<typeof api.listLedger>>>((res) => {
      resolveA = res;
    });
    const pB = new Promise<Awaited<ReturnType<typeof api.listLedger>>>((res) => {
      resolveB = res;
    });
    vi.mocked(api.listLedger).mockReturnValueOnce(pA).mockReturnValueOnce(pB);

    render(<LedgerPanel />);
    // Initial load (A) is in flight — grid is in the loading state.
    await waitFor(() => expect(api.listLedger).toHaveBeenCalledTimes(1));

    // Trigger a second load (B) before A resolves. The Apply button is
    // disabled while a load is in flight (Fix H), so drive it via the
    // search input's Enter-key path (calls onApply() directly) — this is
    // exactly the kind of path that can still race the in-flight load, which
    // is why the guard belongs in load() itself and not just on the button.
    fireEvent.keyDown(screen.getByTestId('bp-ledger-search'), { key: 'Enter' });
    await waitFor(() => expect(api.listLedger).toHaveBeenCalledTimes(2));

    // B resolves first with its data...
    resolveB({
      entries: [makeRow({ id: 'b-row', workflow: 'table.editor' })],
      total: 1,
      page: 1,
      limit: 50,
    });
    await screen.findByTestId('bp-ledger-row-b-row');

    // ...then A (the stale, superseded call) resolves after. It must NOT
    // clobber B's rows.
    resolveA({
      entries: [makeRow({ id: 'a-row', workflow: 'review.letter' })],
      total: 1,
      page: 1,
      limit: 50,
    });

    // Give any (incorrect) state update a chance to land, then assert B's row
    // is still the one shown and A's stale row never appears.
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByTestId('bp-ledger-row-b-row')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-ledger-row-a-row')).toBeNull();
  });

  it('disables Apply and the pager buttons while a load is in flight', async () => {
    let resolveLoad!: (v: Awaited<ReturnType<typeof api.listLedger>>) => void;
    const pending = new Promise<Awaited<ReturnType<typeof api.listLedger>>>((res) => {
      resolveLoad = res;
    });
    vi.mocked(api.listLedger).mockReturnValueOnce(
      Promise.resolve({ entries: [makeRow()], total: 1, page: 1, limit: 50 }),
    );

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    vi.mocked(api.listLedger).mockReturnValueOnce(pending);
    fireEvent.click(screen.getByTestId('bp-ledger-apply'));

    expect(screen.getByTestId('bp-ledger-apply')).toBeDisabled();

    resolveLoad({ entries: [makeRow()], total: 1, page: 1, limit: 50 });
    await waitFor(() => expect(screen.getByTestId('bp-ledger-apply')).not.toBeDisabled());
  });

  it('shows a categories-load error with a retry, and still shows a saved category even when the set failed to load', async () => {
    vi.mocked(api.listLedgerCategories).mockRejectedValue(new Error('boom'));
    const full: LedgerEntryFull = {
      ...makeRow(),
      prompt: 'P',
      system_prompt: null,
      output: 'O',
      category: 'voice',
    };
    vi.mocked(api.getLedgerEntry).mockResolvedValue(full);

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    // The categories fetch failed — an inline, visible error + retry control.
    const alerts = await screen.findAllByRole('alert');
    expect(alerts.some((a) => /categor/i.test(a.textContent ?? ''))).toBe(true);
    const retryBtn = screen.getByRole('button', { name: /try again/i });

    // Expand the row: its stored category ('voice') must be shown/selected
    // even though the category set failed to load (categories === []).
    fireEvent.click(screen.getByTestId('bp-ledger-row-e1'));
    await screen.findByTestId('bp-ledger-annotate-e1');
    const select = screen.getByTestId('bp-ledger-category-e1') as HTMLSelectElement;
    expect(select.value).toBe('voice');
    expect(within(select).getByText('voice')).toBeInTheDocument();

    // Retry succeeds and repopulates the full set.
    vi.mocked(api.listLedgerCategories).mockResolvedValue({
      categories: ['voice', 'structure_tension', 'character'],
    });
    fireEvent.click(retryBtn);
    await waitFor(() => expect(api.listLedgerCategories).toHaveBeenCalledTimes(2));
  });

  it('export button downloads jsonl', async () => {
    const blob = new Blob(['{"id":"e1"}\n'], { type: 'application/x-ndjson' });
    vi.mocked(api.exportLedger).mockResolvedValue(blob);

    const createObjectURL = vi.fn(() => 'blob:mock');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    render(<LedgerPanel />);
    await screen.findByTestId('bp-ledger-row-e1');

    fireEvent.click(screen.getByTestId('bp-ledger-export'));

    await waitFor(() => expect(api.exportLedger).toHaveBeenCalled());
    await waitFor(() => expect(createObjectURL).toHaveBeenCalledWith(blob));
    expect(clickSpy).toHaveBeenCalled();

    clickSpy.mockRestore();
    vi.unstubAllGlobals();
  });
});

describe('LedgerPanel — search by story title (GW 3.8 PR2)', () => {
  beforeEach(() => {
    vi.mocked(api.listLedger).mockResolvedValue({
      entries: [], total: 0, page: 1, limit: 50,
    });
    vi.mocked(api.listLedgerCategories).mockResolvedValue({ categories: [] });
  });
  afterEach(() => vi.clearAllMocks());

  it('applies a partial story-title filter (project_title) to listLedger', async () => {
    render(<LedgerPanel />);
    // let the initial load settle
    await waitFor(() => expect(api.listLedger).toHaveBeenCalled());

    fireEvent.change(screen.getByTestId('bp-ledger-filter-project'), {
      target: { value: 'archive' },
    });
    fireEvent.click(screen.getByTestId('bp-ledger-apply'));

    await waitFor(() => {
      const lastCall = vi.mocked(api.listLedger).mock.calls.at(-1);
      expect(lastCall?.[0]).toEqual(
        expect.objectContaining({ project_title: 'archive' }),
      );
    });
  });

  it('the title filter input is labelled for story title, not project id', () => {
    render(<LedgerPanel />);
    const input = screen.getByTestId('bp-ledger-filter-project');
    expect(input).toHaveAttribute('aria-label', 'Filter by story title');
    expect(input).toHaveAttribute('placeholder', 'Story title');
  });
});
