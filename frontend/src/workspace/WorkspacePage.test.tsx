import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { forwardRef, useImperativeHandle } from 'react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

// Shared spies for the mocked panes' imperative search handles, so the Ctrl+F
// scoping tests can assert WHICH pane's bar the keydown opened.
const search = vi.hoisted(() => ({
  galleyOpen: vi.fn(),
  galleyFocus: vi.fn(),
  galleyIsOpen: vi.fn(() => false),
  tableOpen: vi.fn(),
  tableFocus: vi.fn(),
  tableIsOpen: vi.fn(() => false),
  // When true, the mocked TablePane provides NO imperative handle (paneRef stays
  // null) — the table-crash ErrorBoundary residual behind J5.
  tableHandleMissing: false,
}));

// Heavy children are mocked — this test is only about the selection-toolbar /
// History-dock layering wiring and the Ctrl+F scoping that live in WorkspacePage.
vi.mock('./ManuscriptEditor', () => ({
  ManuscriptEditor: forwardRef(() => <div data-testid="ms-editor" tabIndex={-1} />),
}));
vi.mock('./galley/GalleyPane', () => ({
  GalleyPane: forwardRef(({ children }: { children: React.ReactNode }, ref) => {
    useImperativeHandle(ref, () => ({
      switchTo: () => {},
      openSearch: search.galleyOpen,
      focusSearch: search.galleyFocus,
      isSearchOpen: search.galleyIsOpen,
      reportManuscriptCount: () => {},
    }));
    return <div>{children}</div>;
  }),
}));
vi.mock('./table/TablePane', () => ({
  // TablePane takes its imperative handle via a `paneRef` PROP (not React ref).
  TablePane: ({ paneRef }: { paneRef?: React.Ref<unknown> }) => {
    useImperativeHandle(paneRef, () =>
      search.tableHandleMissing
        ? null
        : {
            postStructured: () => {},
            openSearch: search.tableOpen,
            focusSearch: search.tableFocus,
            isSearchOpen: search.tableIsOpen,
          },
    );
    return (
      <div data-testid="table-pane">
        <textarea data-testid="mock-composer" aria-label="composer" />
      </div>
    );
  },
}));
vi.mock('./JobTray', () => ({ JobTray: () => null }));
vi.mock('./HistoryRail', () => ({ HistoryRail: () => <div /> }));
vi.mock('./api', () => ({
  getProjectMeta: vi.fn().mockResolvedValue({ id: 'p1', title: 'The Draft', story_type: 'novel' }),
  listReviews: vi.fn().mockResolvedValue([]),
  getReview: vi.fn(),
  getTableCost: vi.fn().mockResolvedValue({ total_usd: 0, ai_calls: 0 }),
  ManuscriptApiError: class ManuscriptApiError extends Error {},
}));

import { WorkspacePage } from './WorkspacePage';

/** A minimal Selection stand-in whose anchor is inside a manuscript block. */
function fakeSelection(anchorNode: Node | null, text: string): Selection {
  return {
    isCollapsed: text.length === 0,
    anchorNode,
    focusNode: anchorNode,
    rangeCount: 1,
    toString: () => text,
    removeAllRanges: () => {},
    getRangeAt: () => ({
      getBoundingClientRect: () => ({
        top: 100, left: 50, width: 200, height: 18,
        right: 250, bottom: 118, x: 50, y: 100, toJSON: () => ({}),
      }),
    }),
  } as unknown as Selection;
}

async function renderPage() {
  const view = render(
    <MemoryRouter initialEntries={['/write/p1']}>
      <Routes>
        <Route path="/write/:id" element={<WorkspacePage />} />
      </Routes>
    </MemoryRouter>,
  );
  // Flush the getProjectMeta/listReviews microtasks so no state update is left
  // dangling outside act().
  await act(async () => {});
  return view;
}

beforeEach(() => {
  document.body.textContent = '';
  vi.restoreAllMocks();
});

describe('WorkspacePage — selection toolbar vs. History dock layering (E5)', () => {
  it('opening History clears an active selection toolbar', async () => {
    await renderPage();

    // Establish a live selection over a manuscript block.
    const block = document.createElement('p');
    block.setAttribute('data-block-id', 'b1');
    block.textContent = 'the rain fell hard';
    document.body.appendChild(block);
    vi.spyOn(window, 'getSelection').mockReturnValue(fakeSelection(block.firstChild, 'rain fell'));

    act(() => {
      fireEvent.mouseUp(document);
    });
    // The red-pencil toolbar is up.
    expect(screen.getByRole('toolbar', { name: /selection actions/i })).toBeInTheDocument();

    // Open History — the toolbar (z 60) must not strand under the dock/scrim.
    act(() => {
      fireEvent.click(screen.getByTestId('bp-history-toggle'));
    });
    expect(screen.queryByRole('toolbar', { name: /selection actions/i })).toBeNull();
  });
});

describe('WorkspacePage — top-bar navigation (GW3.1 #8)', () => {
  it('offers a Library link home and a direct Config link (model config one click away)', async () => {
    await renderPage();
    const library = screen.getByRole('link', { name: /library/i });
    expect(library).toHaveAttribute('href', '/');
    // UAT #3: the "Studio" nav link is now labelled "Config" (route unchanged).
    const config = screen.getByRole('link', { name: /^config$/i });
    expect(config).toHaveAttribute('href', '/studio');
  });
});

describe('WorkspacePage — Ctrl+F scoping (Binding 8, Task 14)', () => {
  beforeEach(() => {
    search.galleyOpen.mockClear();
    search.galleyFocus.mockClear();
    search.tableOpen.mockClear();
    search.tableFocus.mockClear();
    search.galleyIsOpen.mockReturnValue(false);
    search.tableIsOpen.mockReturnValue(false);
    search.tableHandleMissing = false;
  });

  it('no focus (or manuscript focus) → opens the GALLEY bar (default)', async () => {
    await renderPage();
    act(() => {
      fireEvent.keyDown(window, { key: 'f', ctrlKey: true });
    });
    expect(search.galleyOpen).toHaveBeenCalledOnce();
    expect(search.tableOpen).not.toHaveBeenCalled();
  });

  it('focus in the composer → opens the TABLE bar', async () => {
    await renderPage();
    act(() => {
      screen.getByTestId('mock-composer').focus();
    });
    act(() => {
      fireEvent.keyDown(window, { key: 'f', metaKey: true });
    });
    expect(search.tableOpen).toHaveBeenCalledOnce();
    expect(search.galleyOpen).not.toHaveBeenCalled();
  });

  it('a second Ctrl+F on an already-open galley bar re-focuses instead of reopening', async () => {
    search.galleyIsOpen.mockReturnValue(true);
    await renderPage();
    act(() => {
      fireEvent.keyDown(window, { key: 'f', ctrlKey: true });
    });
    expect(search.galleyFocus).toHaveBeenCalledOnce();
    expect(search.galleyOpen).not.toHaveBeenCalled();
  });

  it('J5: focus in a CRASHED table (no pane handle) falls back to the galley bar and never throws', async () => {
    search.tableHandleMissing = true;
    await renderPage();
    act(() => {
      screen.getByTestId('mock-composer').focus();
    });
    expect(() => {
      act(() => {
        fireEvent.keyDown(window, { key: 'f', ctrlKey: true });
      });
    }).not.toThrow();
    // sane fallback: the galley bar (always mounted) opens; the missing table
    // handle didn't strand Ctrl+F in a dead end.
    expect(search.galleyOpen).toHaveBeenCalledOnce();
    expect(search.tableOpen).not.toHaveBeenCalled();
  });
});
