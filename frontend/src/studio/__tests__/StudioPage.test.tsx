/**
 * StudioPage (Phase 5, Task V8) — the global Studio shell + its three panels.
 *
 * The api module is mocked (partial — the real ManuscriptApiError is kept so
 * the panels' error translation runs). No network, ever. `each_panel_has_
 * empty_loading_error` drives every panel through the standing-rule states.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { StudioPage } from '../StudioPage';
import { RulesPanel } from '../RulesPanel';
import { ModelsPanel } from '../ModelsPanel';
import { LedgerPanel } from '../LedgerPanel';
import { APP_VERSION } from '../../version';

vi.mock('../../workspace/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../workspace/api')>();
  return {
    ...actual,
    getStudioModels: vi.fn(),
    putStudioModels: vi.fn(),
    resetStudioModel: vi.fn(),
    listLedger: vi.fn(),
    getLedgerEntry: vi.fn(),
    exportLedger: vi.fn(),
    getRuleCounters: vi.fn(),
    listCalibrationRules: vi.fn(),
    createCalibrationRule: vi.fn(),
    deleteCalibrationRule: vi.fn(),
    listCalibrationExamples: vi.fn(),
    createCalibrationExample: vi.fn(),
    deleteCalibrationExample: vi.fn(),
  };
});

import * as api from '../../workspace/api';

const pending = () => new Promise<never>(() => {});

function resolveHappyDefaults() {
  vi.mocked(api.listCalibrationRules).mockResolvedValue([]);
  vi.mocked(api.listCalibrationExamples).mockResolvedValue([]);
  vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });
  vi.mocked(api.getStudioModels).mockResolvedValue({ routes: {}, managed: [] });
  vi.mocked(api.listLedger).mockResolvedValue({ entries: [], total: 0, page: 1, limit: 50 });
}

beforeEach(() => {
  vi.clearAllMocks();
  resolveHappyDefaults();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('StudioPage shell', () => {
  it('renders the three-panel switcher and defaults to Rules & Examples', async () => {
    render(
      <MemoryRouter>
        <StudioPage />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('bp-studio-tab-rules')).toBeInTheDocument();
    expect(screen.getByTestId('bp-studio-tab-models')).toBeInTheDocument();
    expect(screen.getByTestId('bp-studio-tab-ledger')).toBeInTheDocument();
    // Default panel is Rules & Examples.
    await waitFor(() => expect(screen.getByTestId('bp-studio-rules')).toBeInTheDocument());
  });

  it('switches panels when a tab is clicked', async () => {
    render(
      <MemoryRouter>
        <StudioPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('bp-studio-tab-models'));
    await waitFor(() => expect(screen.getByTestId('bp-studio-models')).toBeInTheDocument());
    expect(screen.queryByTestId('bp-studio-rules')).toBeNull();

    fireEvent.click(screen.getByTestId('bp-studio-tab-ledger'));
    await waitFor(() => expect(screen.getByTestId('bp-studio-ledger')).toBeInTheDocument());
  });

  it('renders the wordmark version tick from the shared APP_VERSION constant', () => {
    const { container } = render(
      <MemoryRouter>
        <StudioPage />
      </MemoryRouter>,
    );
    const tick = container.querySelector('.bp-tick');
    expect(tick).not.toBeNull();
    expect(tick?.textContent).toBe(APP_VERSION);
  });
});

describe('slice 7 — "← The desk" back navigation', () => {
  function stubHistoryLength(value: number) {
    Object.defineProperty(window.history, 'length', { configurable: true, value });
  }

  function renderWithRoutes(entries: string[], index: number) {
    return render(
      <MemoryRouter initialEntries={entries} initialIndex={index}>
        <Routes>
          <Route path="/" element={<div>LIBRARY VIEW</div>} />
          <Route path="/write/:id" element={<div>WORKSPACE p1</div>} />
          <Route path="/studio" element={<StudioPage />} />
        </Routes>
      </MemoryRouter>,
    );
  }

  it('returns to the originating Table view (not the Library) when there is history', () => {
    // Came from /write/p1 → /studio; the old static to="/" dumped you at the Library.
    stubHistoryLength(3);
    renderWithRoutes(['/write/p1', '/studio'], 1);
    fireEvent.click(screen.getByTestId('bp-studio-back'));
    expect(screen.getByText('WORKSPACE p1')).toBeInTheDocument();
  });

  it('falls back to the Library when Studio was opened directly (no in-app history)', () => {
    stubHistoryLength(1);
    renderWithRoutes(['/studio'], 0);
    fireEvent.click(screen.getByTestId('bp-studio-back'));
    expect(screen.getByText('LIBRARY VIEW')).toBeInTheDocument();
  });
});

describe('each_panel_has_empty_loading_error', () => {
  it('every panel ships a skeleton, an honest empty state, and an error+retry', async () => {
    // --- Rules & Examples panel ------------------------------------------
    vi.mocked(api.listCalibrationRules).mockReturnValue(pending());
    const rulesLoading = render(<RulesPanel />);
    expect(screen.getByTestId('bp-rules-skel')).toBeInTheDocument();
    rulesLoading.unmount();

    resolveHappyDefaults();
    const rulesEmpty = render(<RulesPanel />);
    expect(await screen.findByTestId('bp-rules-empty')).toBeInTheDocument();
    rulesEmpty.unmount();

    vi.mocked(api.listCalibrationRules).mockRejectedValue(
      new api.ManuscriptApiError(500, 'boom'),
    );
    const rulesError = render(<RulesPanel />);
    expect(await screen.findByTestId('bp-rules-error')).toBeInTheDocument();
    // Retry re-runs the load.
    resolveHappyDefaults();
    fireEvent.click(screen.getByText('Try again'));
    expect(await screen.findByTestId('bp-rules-empty')).toBeInTheDocument();
    rulesError.unmount();

    // --- Models panel -----------------------------------------------------
    vi.mocked(api.getStudioModels).mockReturnValue(pending());
    const modelsLoading = render(<ModelsPanel />);
    expect(screen.getByTestId('bp-models-skel')).toBeInTheDocument();
    modelsLoading.unmount();

    vi.mocked(api.getStudioModels).mockResolvedValue({ routes: {}, managed: [] });
    const modelsEmpty = render(<ModelsPanel />);
    expect(await screen.findByTestId('bp-models-empty')).toBeInTheDocument();
    modelsEmpty.unmount();

    vi.mocked(api.getStudioModels).mockRejectedValue(new api.ManuscriptApiError(500, 'boom'));
    const modelsError = render(<ModelsPanel />);
    expect(await screen.findByTestId('bp-models-error')).toBeInTheDocument();
    modelsError.unmount();

    // --- Ledger panel -----------------------------------------------------
    vi.mocked(api.listLedger).mockReturnValue(pending());
    const ledgerLoading = render(<LedgerPanel />);
    expect(screen.getByTestId('bp-ledger-skel')).toBeInTheDocument();
    ledgerLoading.unmount();

    vi.mocked(api.listLedger).mockResolvedValue({ entries: [], total: 0, page: 1, limit: 50 });
    const ledgerEmpty = render(<LedgerPanel />);
    expect(await screen.findByTestId('bp-ledger-empty')).toBeInTheDocument();
    ledgerEmpty.unmount();

    vi.mocked(api.listLedger).mockRejectedValue(new api.ManuscriptApiError(500, 'boom'));
    const ledgerError = render(<LedgerPanel />);
    expect(await screen.findByTestId('bp-ledger-error')).toBeInTheDocument();
    ledgerError.unmount();
  });
});
