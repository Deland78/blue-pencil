/**
 * WorkspacePage — "Commit section to canon" on a concept selection (GW3.3 §5.6).
 *
 * The GW3.3 successor to the retired ConceptGalleyDoc per-block button: a
 * selection anywhere inside a concept block queues a canon extraction over that
 * block's WHOLE text. WorkspacePage reads the whole anchor block via the concept
 * editor handle's `getBlockText(selection.pid)` — so the POST carries the FULL
 * section, never the partial span the writer happened to highlight — and shares
 * the "Pull facts" acknowledgement notice (label "Commit section"). A getBlockText
 * miss (no such block / blank) is an honest error with NO network call.
 *
 * `useTextSelection` is mocked to a FIXED concept selection so the SelectionToolbar
 * renders deterministically. Its own file (vi.mock is file-scoped), cloned from
 * WorkspacePagePullFacts.test.tsx. The concept editor mounts for real (TipTap in
 * jsdom) so getBlockText walks a live doc.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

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

// A non-empty manuscript so no concept-first auto-flip — the test drives the tab.
const MANUSCRIPT = {
  id: 'm1',
  project_id: 'p1',
  kind: 'manuscript',
  blocks: [{ id: 'b1', type: 'paragraph', text: 'Manuscript line.', origin: 'writer' }],
  version_count: 0,
  word_count: 2,
  updated_at: '2026-07-05T12:00:00.000Z',
};

const SECTION_TEXT = 'A city that forgets its dead, and so forgets itself.';
const CONCEPT = {
  id: 'cdoc',
  project_id: 'p1',
  kind: 'concept',
  blocks: [{ id: 'c1', type: 'paragraph', text: SECTION_TEXT, origin: 'writer' }],
  beats: [],
  source_session_ids: [],
  word_count: 10,
  updated_at: '2026-07-11T00:00:00.000Z',
};

function installFetch(extract: () => Promise<Response>): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn((url: string) => {
    if (url.includes('/canon/extract')) return extract();
    if (url.includes('/table/cost'))
      return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
    if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/story/concept')) return Promise.resolve(jsonResponse(CONCEPT));
    if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(MANUSCRIPT));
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

function extractCall(fetchMock: ReturnType<typeof vi.fn>): [string, RequestInit] | undefined {
  return fetchMock.mock.calls.find(([u]) => String(u).includes('/canon/extract')) as
    | [string, RequestInit]
    | undefined;
}

/** Mount + load the concept editor (so getBlockText can read block c1). */
async function openLoadedConcept(): Promise<void> {
  await screen.findByTestId('bp-editor-slot'); // manuscript up
  fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
  await screen.findByTestId('bp-concept-editor-slot');
  // The block text in the live doc is what getBlockText walks — wait for it.
  await screen.findByText(SECTION_TEXT);
}

beforeEach(() => {
  mockSel.value = null;
  mockSel.clear.mockClear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('WorkspacePage — "Commit section to canon" (GW3.3 §5.6)', () => {
  it('POSTs the WHOLE anchor block (not the partial selection) + acknowledges + clears', async () => {
    // The selection is only a PARTIAL span inside block c1.
    mockSel.value = {
      doc: 'concept', blockId: null, pid: 'c1',
      text: 'forgets its dead', rect: mockSel.ZERO_RECT,
    };
    const fetchMock = installFetch(() => Promise.resolve(jsonResponse({ job_id: 'job-c' })));
    renderWorkspace();
    await openLoadedConcept();

    fireEvent.click(await screen.findByRole('button', { name: /commit section to canon/i }));

    // The POST carries the FULL block text — getBlockText(pid), not selection.text.
    const call = extractCall(fetchMock);
    expect(call).toBeTruthy();
    const [, init] = call!;
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      text: SECTION_TEXT,
      source: 'concept',
      source_ref: 'c1',
    });

    // Resolved ack: NON-promissory ("any new"), NAMES the section (X4b/c),
    // labeled for the commit-section verb, and it clears the selection.
    const notice = await screen.findByTestId('bp-pull-notice');
    await waitFor(() =>
      expect(notice).toHaveTextContent(/any new facts will appear at the desk/i),
    );
    // The named snippet (first ~8 words) resolves the anchor-only ambiguity.
    expect(notice).toHaveTextContent('A city that forgets its dead, and so');
    expect(within(notice).getByText('Commit section')).toBeInTheDocument();
    expect(mockSel.clear).toHaveBeenCalled();
  });

  it('X4: stages the ack — "Committing…" during the round-trip, then the named note', async () => {
    mockSel.value = {
      doc: 'concept', blockId: null, pid: 'c1',
      text: 'forgets its dead', rect: mockSel.ZERO_RECT,
    };
    let resolveExtract!: (r: Response) => void;
    installFetch(() => new Promise<Response>((res) => { resolveExtract = res; }));
    renderWorkspace();
    await openLoadedConcept();

    fireEvent.click(await screen.findByRole('button', { name: /commit section to canon/i }));

    // In-flight: honest, does NOT yet promise facts.
    const notice = await screen.findByTestId('bp-pull-notice');
    expect(notice).toHaveTextContent(/committing this section/i);
    expect(notice).not.toHaveTextContent(/will appear at the desk/i);

    // Resolve → the named, non-promissory ack.
    await act(async () => {
      resolveExtract(jsonResponse({ job_id: 'job-x' }));
    });
    await waitFor(() =>
      expect(notice).toHaveTextContent(/any new facts will appear at the desk/i),
    );
    expect(notice).toHaveTextContent('A city that forgets its dead, and so');
  });

  it('a getBlockText MISS (pid not in the doc) is an honest error with NO network call', async () => {
    mockSel.value = {
      doc: 'concept', blockId: null, pid: 'ghost',
      text: 'forgets its dead', rect: mockSel.ZERO_RECT,
    };
    const fetchMock = installFetch(() => Promise.resolve(jsonResponse({ job_id: 'x' })));
    renderWorkspace();
    await openLoadedConcept();

    fireEvent.click(await screen.findByRole('button', { name: /commit section to canon/i }));

    // Honest error, no extraction queued.
    const notice = await screen.findByTestId('bp-pull-notice');
    expect(notice).toHaveAttribute('role', 'alert');
    expect(notice).toHaveTextContent(/couldn.t find that section/i);
    expect(extractCall(fetchMock)).toBeUndefined();
    expect(mockSel.clear).toHaveBeenCalled();
  });

  it('a failed extraction surfaces a STICKY error notice labeled "Commit section" (no raw status)', async () => {
    mockSel.value = {
      doc: 'concept', blockId: null, pid: 'c1',
      text: 'forgets its dead', rect: mockSel.ZERO_RECT,
    };
    installFetch(() => Promise.resolve(new Response('boom', { status: 500 })));
    renderWorkspace();
    await openLoadedConcept();

    fireEvent.click(await screen.findByRole('button', { name: /commit section to canon/i }));

    await waitFor(() => {
      const notice = screen.getByTestId('bp-pull-notice');
      expect(notice).toHaveAttribute('role', 'alert');
      expect(notice).toHaveTextContent(/couldn.t commit this section/i);
    });
    const notice = screen.getByTestId('bp-pull-notice');
    expect(within(notice).getByText('Commit section')).toBeInTheDocument();
    expect(notice.textContent).not.toMatch(/500/);
    // Dismissible — never a dead notice.
    expect(screen.getByTestId('bp-pull-notice-close')).toBeInTheDocument();
  });

  it('X3: a commit-section MISS holds under a later pull-facts resolution (seq claimed)', async () => {
    // pid is absent from the doc → commit-section misses (no network). The
    // selection.text still lets Pull facts queue an in-flight extract; its late
    // resolution must NOT clobber the honest miss error.
    mockSel.value = {
      doc: 'concept', blockId: null, pid: 'ghost',
      text: 'a partial span', rect: mockSel.ZERO_RECT,
    };
    let resolvePull!: (r: Response) => void;
    installFetch(() => new Promise<Response>((res) => { resolvePull = res; }));
    renderWorkspace();
    await openLoadedConcept(); // concept has block c1, NOT 'ghost'

    // 1) Pull facts — claims the shared notice (seq=1), in-flight.
    fireEvent.click(await screen.findByRole('button', { name: /pull facts/i }));
    const notice = await screen.findByTestId('bp-pull-notice');
    await waitFor(() => expect(notice).toHaveTextContent(/pulling facts/i));

    // 2) Commit section on a MISSING pid — must claim the notice (seq→2) + error.
    fireEvent.click(screen.getByRole('button', { name: /commit section to canon/i }));
    await waitFor(() => expect(notice).toHaveTextContent(/couldn.t find that section/i));

    // 3) The older pull-facts resolves — it must NOT overwrite the miss error.
    await act(async () => {
      resolvePull(jsonResponse({ job_id: 'job-p' }));
    });
    await waitFor(() => expect(notice).toHaveTextContent(/couldn.t find that section/i));
    expect(notice).not.toHaveTextContent(/arrive at the desk/i);
  });
});
