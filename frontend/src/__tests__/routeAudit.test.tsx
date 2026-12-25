/**
 * Route audit (Phase 5, Task V9) — the legacy `/calibration` surface is retired
 * in favor of the global Studio. This pins two guarantees a third party can run:
 *   1. `/calibration` REDIRECTS to `/studio` (the `<Navigate>` redirect target
 *      needs no mock; the legacy CalibrationPage component itself was deleted
 *      in the Phase-6 kill list — see deadCodeRemoved.test.ts).
 *   2. `/studio` renders the Studio page.
 *
 * The heavy route elements are mocked to sentinels so the test exercises ONLY
 * the routing table, hermetically (no data fetches, no auth context work).
 */
import type { ReactNode } from 'react';
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import App from '../App';

vi.mock('../context/AuthContext', () => ({
  AuthProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock('../studio/StudioPage', () => ({
  StudioPage: () => <div data-testid="studio-page">STUDIO</div>,
}));
vi.mock('../workspace/LibraryPage', () => ({
  LibraryPage: () => <div data-testid="library-page">LIBRARY</div>,
}));
vi.mock('../workspace/WorkspacePage', () => ({
  WorkspacePage: () => <div data-testid="workspace-page">WORKSPACE</div>,
}));
vi.mock('../pages/CreateProject', () => ({
  CreateProject: () => <div>CREATE</div>,
}));
vi.mock('../pages/ProjectDetail', () => ({
  ProjectDetail: () => <div>DETAIL</div>,
}));
vi.mock('../components/PendingDeletions', () => ({
  PendingDeletions: () => <div>PENDING</div>,
}));
vi.mock('../components/Layout', () => ({
  Layout: () => <div data-testid="legacy-layout">LAYOUT</div>,
}));

function visit(path: string) {
  window.history.pushState({}, '', path);
  return render(<App />);
}

describe('route audit (V9)', () => {
  beforeEach(() => {
    window.history.pushState({}, '', '/');
  });

  it('calibration_route_redirects_to_studio', async () => {
    visit('/calibration');
    // The redirect lands on Studio; the legacy CalibrationPage never renders.
    expect(await screen.findByTestId('studio-page')).toBeInTheDocument();
    expect(screen.queryByTestId('calibration-page')).toBeNull();
  });

  it('studio_route_renders_studio', async () => {
    visit('/studio');
    expect(await screen.findByTestId('studio-page')).toBeInTheDocument();
  });
});
