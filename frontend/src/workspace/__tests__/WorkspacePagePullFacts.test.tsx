/**
 * WorkspacePage — "Pull facts" on a selection (GW3 P6 #1).
 *
 * The floating SelectionToolbar's Phase-6 "Pull facts" verb queues the A4 canon
 * extraction job for the writer's selection (concept→CONCEPT / manuscript→DRAFT,
 * the block/pid id is the source_ref) and surfaces an honest acknowledgement —
 * never a silent no-op.
 *
 * `useTextSelection` is mocked to return a FIXED selection so the toolbar renders
 * deterministically (jsdom can't drive a real DOM Selection over the galley). It
 * lives in its OWN file because `vi.mock` is file-scoped — mocking the selection
 * hook here must not perturb WorkspacePage.test.tsx.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

// A mutable holder for the mocked selection + a stable clear spy (hoisted so the
// vi.mock factory below — itself hoisted — can read it). Each test sets `.value`.
const mockSel = vi.hoisted(() => {
  const ZERO_RECT = {
    top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0,
    toJSON: () => ({}),
  };
  return {
    ZERO_RECT,
    value: null as null | {
      doc: string; blockId: string | null; pid?: string; text: string; rect: unknown;
    },
    clear: vi.fn(),
  };
});

vi.mock('../table/useTextSelection', () => ({
  useTextSelection: () => ({ selection: mockSel.value, clear: mockSel.clear }),
}));

import { WorkspacePage } from '../WorkspacePage';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const MANUSCRIPT = {
  id: 'm1',
  project_id: 'p1',
  kind: 'manuscript',
  blocks: [
    { id: 'b1', type: 'paragraph', text: 'Hello world here', origin: 'writer' },
    { id: 'b2', type: 'paragraph', text: 'Foo bar', origin: 'writer' },
  ],
  version_count: 0,
  word_count: 5,
  updated_at: '2026-07-05T12:00:00.000Z',
};

const EMPTY_CONCEPT = {
  id: 'c1', project_id: 'p1', kind: 'concept', blocks: [], beats: [],
  source_session_ids: [], word_count: 0, updated_at: '2026-07-11T00:00:00.000Z',
};

/**
 * A WorkspacePage fetch mock (shape lifted from WorkspacePage.test.tsx) whose
 * `/canon/extract` POST is driven by the supplied `extract` responder so a test
 * can make it resolve `{ job_id }` or reject.
 */
function installFetch(extract: () => Promise<Response>): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn((url: string) => {
    if (url.includes('/canon/extract')) return extract();
    if (url.includes('/table/cost'))
      return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
    if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(MANUSCRIPT));
    if (url.includes('/story/concept')) return Promise.resolve(jsonResponse(EMPTY_CONCEPT));
    if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
    return Promise.resolve(
      jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }),
    );
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderWorkspace() {
  return render(
    <MemoryRouter initialEntries={['/write/p1']}>
      <Routes>
        <Route path="/write/:id" element={<WorkspacePage />} />
      </Routes>
    </MemoryRouter>,
  );
}

/** The recorded fetch call that hit /canon/extract (or undefined). */
function extractCall(fetchMock: ReturnType<typeof vi.fn>): [string, RequestInit] | undefined {
  return fetchMock.mock.calls.find(([u]) => String(u).includes('/canon/extract')) as
    | [string, RequestInit]
    | undefined;
}

beforeEach(() => {
  mockSel.value = null;
  mockSel.clear.mockClear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('WorkspacePage — "Pull facts" on a selection (GW3 P6 #1)', () => {
  it('a concept selection POSTs source:concept + source_ref:pid and acknowledges', async () => {
    mockSel.value = {
      doc: 'concept', blockId: null, pid: 'c1',
      text: 'A city that forgets its dead.', rect: mockSel.ZERO_RECT,
    };
    const fetchMock = installFetch(() => Promise.resolve(jsonResponse({ job_id: 'job-x' })));
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');

    fireEvent.click(await screen.findByRole('button', { name: /pull facts/i }));

    // Honest acknowledgement surfaces.
    expect(await screen.findByTestId('bp-pull-notice')).toBeInTheDocument();
    // The job was queued for the concept span, source_ref = the pid.
    const call = extractCall(fetchMock);
    expect(call).toBeTruthy();
    const [, init] = call!;
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      text: 'A city that forgets its dead.',
      source: 'concept',
      source_ref: 'c1',
    });
    // Settle the resolved-branch state update (avoids a dangling act).
    await waitFor(() =>
      expect(screen.getByTestId('bp-pull-notice')).toHaveTextContent(/arrive at the desk/i),
    );
  });

  it('a manuscript selection POSTs source:manuscript + source_ref:blockId', async () => {
    mockSel.value = {
      doc: 'manuscript', blockId: 'm1', pid: undefined,
      text: 'The relay hums under the floor.', rect: mockSel.ZERO_RECT,
    };
    const fetchMock = installFetch(() => Promise.resolve(jsonResponse({ job_id: 'job-y' })));
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');

    fireEvent.click(await screen.findByRole('button', { name: /pull facts/i }));

    expect(await screen.findByTestId('bp-pull-notice')).toBeInTheDocument();
    const call = extractCall(fetchMock);
    expect(call).toBeTruthy();
    const [, init] = call!;
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      text: 'The relay hums under the floor.',
      source: 'manuscript',
      source_ref: 'm1',
    });
    await waitFor(() =>
      expect(screen.getByTestId('bp-pull-notice')).toHaveTextContent(/arrive at the desk/i),
    );
  });

  it('a stale pull response never clobbers a newer pull’s notice (request-tagged)', async () => {
    mockSel.value = {
      doc: 'manuscript', blockId: 'b1', pid: undefined,
      text: 'Hello world here', rect: mockSel.ZERO_RECT,
    };
    // Two in-flight extracts; capture each so the test controls resolution order.
    const deferreds: Array<(r: Response) => void> = [];
    installFetch(() => new Promise<Response>((resolve) => { deferreds.push(resolve); }));
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');

    const pull = await screen.findByRole('button', { name: /pull facts/i });
    fireEvent.click(pull); // pull #1 (will become stale)
    fireEvent.click(pull); // pull #2 (the current one)
    await waitFor(() => expect(deferreds.length).toBe(2));

    // The CURRENT pull (#2) settles first → the honest queued note.
    deferreds[1](jsonResponse({ job_id: 'job-2' }));
    await waitFor(() =>
      expect(screen.getByTestId('bp-pull-notice')).toHaveTextContent(/arrive at the desk/i),
    );

    // The STALE pull (#1) now FAILS — it must NOT overwrite the current notice
    // with a spurious error the writer can't act on.
    deferreds[0](new Response('boom', { status: 500 }));
    await waitFor(() =>
      expect(screen.getByTestId('bp-pull-notice')).toHaveTextContent(/arrive at the desk/i),
    );
    expect(screen.getByTestId('bp-pull-notice')).not.toHaveTextContent(/couldn.t pull facts/i);
  });

  it('a failed extraction surfaces an honest error (alert, human copy, no raw status)', async () => {
    mockSel.value = {
      doc: 'concept', blockId: null, pid: 'c1',
      text: 'A city that forgets its dead.', rect: mockSel.ZERO_RECT,
    };
    // 500 with a non-JSON body → the client throws with no server detail.
    installFetch(() => Promise.resolve(new Response('boom', { status: 500 })));
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');

    fireEvent.click(await screen.findByRole('button', { name: /pull facts/i }));

    // The notice flips to an error slip: role=alert, human copy, never "status 500".
    await waitFor(() => {
      const notice = screen.getByTestId('bp-pull-notice');
      expect(notice).toHaveAttribute('role', 'alert');
      expect(notice).toHaveTextContent(/couldn.t pull facts/i);
    });
    const notice = screen.getByTestId('bp-pull-notice');
    expect(notice.textContent).not.toMatch(/500/);
    // A dismiss control (never a dead notice that can't be cleared).
    expect(screen.getByTestId('bp-pull-notice-close')).toBeInTheDocument();
  });
});
