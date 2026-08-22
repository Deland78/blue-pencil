import { describe, it, expect, beforeEach, vi } from 'vitest';
import { createRef } from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';

import { TablePane, type TablePaneHandle } from './TablePane';
import type { TableTurn } from '../api';
import type { UseTableStreamResult } from './useTableStream';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    listAllTableTurns: vi.fn(),
    listTableTurns: vi.fn(),
    postTableTurn: vi.fn(),
    listJobs: vi.fn(),
  };
});

// A STABLE mocked useDomFind (module-constant object so its identity never
// changes across renders — a fresh object would loop TablePane's search effect).
// It records every setQuery call so we can assert the K2/L trigger discipline
// (single apply per keystroke; the BACKGROUND turns-change re-apply carries the
// { preserveIndex, skipScroll } options; user-initiated applies carry none).
const setQuerySpy = vi.fn();
const domFindStub = {
  supported: false,
  setQuery: (q: string, _opts: unknown, applyOpts?: unknown) => {
    setQuerySpy(q, _opts, applyOpts);
    return { current: q.length ? 1 : 0, total: q.length ? 2 : 0, capped: false };
  },
  next: () => ({ current: 1, total: 2, capped: false }),
  prev: () => ({ current: 1, total: 2, capped: false }),
  clear: () => {},
};
vi.mock('../search/useDomFind', async (importActual) => {
  const actual = await importActual<typeof import('../search/useDomFind')>();
  return { ...actual, useDomFind: () => domFindStub };
});

let streamState: UseTableStreamResult = {
  liveTurns: [], streaming: false, failed: false, error: null, connectionLost: false, reset: vi.fn(),
};
vi.mock('./useTableStream', () => ({
  useTableStream: () => streamState,
}));

const listMock = api.listAllTableTurns as unknown as ReturnType<typeof vi.fn>;
const tailMock = api.listTableTurns as unknown as ReturnType<typeof vi.fn>;
const postMock = api.postTableTurn as unknown as ReturnType<typeof vi.fn>;
const listJobsMock = api.listJobs as unknown as ReturnType<typeof vi.fn>;

function storedTurn(overrides: Partial<TableTurn> = {}): TableTurn {
  return {
    id: 's1', project_id: 'p1', seq: 1, speaker: 'author', kind: 'text',
    text: 'the cat sat', quotes: [], addressed: 'editor',
    created_at: '2026-07-10T12:00:00.000Z', ...overrides,
  };
}

beforeEach(() => {
  setQuerySpy.mockReset();
  listMock.mockReset();
  listMock.mockResolvedValue([storedTurn({ id: 's1', seq: 1, text: 'the cat sat' }), storedTurn({ id: 's2', seq: 2, speaker: 'editor', text: 'a cat and a cat' })]);
  tailMock.mockReset();
  tailMock.mockResolvedValue([]);
  postMock.mockReset();
  listJobsMock.mockReset();
  listJobsMock.mockResolvedValue([]);
  streamState = { liveTurns: [], streaming: false, failed: false, error: null, connectionLost: false, reset: vi.fn() };
});

function renderPane(paneRef: React.Ref<TablePaneHandle>) {
  return render(
    <TablePane projectId="p1" quotes={[]} onRemoveQuote={vi.fn()} onSent={vi.fn()} paneRef={paneRef} />,
  );
}

describe('TablePane — conversation search trigger discipline (K2 + L)', () => {
  it('L: a keystroke triggers exactly ONE apply (handler only — the effect no longer double-fires)', async () => {
    const paneRef = createRef<TablePaneHandle>();
    renderPane(paneRef);
    await screen.findByText('the cat sat');

    act(() => paneRef.current!.openSearch());
    await screen.findByTestId('bp-search-bar');
    // let the whole-thread page settle so typing isn't gated by searchPaging
    await waitFor(() => expect(screen.queryByTestId('bp-search-loading')).toBeNull());
    setQuerySpy.mockClear();

    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'cat' } });
    // single trigger — one setQuery for the keystroke (not handler AND effect)
    await waitFor(() => expect(setQuerySpy).toHaveBeenCalledTimes(1));
    // user-initiated: no background apply options (fresh index + scroll)
    expect(setQuerySpy.mock.calls[0][0]).toBe('cat');
    expect(setQuerySpy.mock.calls[0][2]).toBeUndefined();
  });

  it('K2: a BACKGROUND turns change re-applies with { preserveIndex, skipScroll } (no index reset / scroll yank)', async () => {
    const paneRef = createRef<TablePaneHandle>();
    postMock.mockResolvedValue({ turn: storedTurn({ id: 's3', seq: 3, text: 'a note' }), job_id: null });
    renderPane(paneRef);
    await screen.findByText('the cat sat');

    act(() => paneRef.current!.openSearch());
    await screen.findByTestId('bp-search-bar');
    await waitFor(() => expect(screen.queryByTestId('bp-search-loading')).toBeNull());
    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'cat' } });
    await waitFor(() => expect(setQuerySpy).toHaveBeenCalled());
    setQuerySpy.mockClear();

    // Grow the transcript while searching (a posted line) — a background change.
    fireEvent.change(screen.getByLabelText('Message the table'), { target: { value: 'a note' } });
    fireEvent.keyDown(screen.getByLabelText('Message the table'), { key: 'Enter' });

    await waitFor(() => expect(setQuerySpy).toHaveBeenCalled());
    const last = setQuerySpy.mock.calls.at(-1)!;
    expect(last[0]).toBe('cat'); // re-applied the same query
    expect(last[2]).toEqual({ preserveIndex: true, skipScroll: true });
  });
});
