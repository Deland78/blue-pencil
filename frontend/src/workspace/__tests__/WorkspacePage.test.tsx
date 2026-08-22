/**
 * WorkspacePage (GW3 Phase 1, Task 4) — the two-pane "Desk" shell.
 *
 * The rail stack is retired. The shell is now a Galley pane (the manuscript)
 * on the left and a Table pane (a placeholder region this task; Task 7 fills it
 * with the composer) on the right, with History docked behind a top-bar toggle.
 *
 * `fetch` is mocked so the project-meta, manuscript, review, and version calls
 * resolve without a backend; EventSource is absent in jsdom, so the tray's SSE
 * path is intentionally not exercised here.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useNavigate } from 'react-router-dom';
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

// A minimal empty concept doc, so any test that mounts the concept editor (a
// scope flip to Concept) resolves its GET honestly rather than misparsing the
// project-meta fallthrough.
const EMPTY_CONCEPT = {
  id: 'c1', project_id: 'p1', kind: 'concept', blocks: [], beats: [],
  source_session_ids: [], word_count: 0, updated_at: '2026-07-11T00:00:00.000Z',
};

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn((url: string) => {
    if (url.includes('/table/cost'))
      return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
    if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/docs/concept/versions')) return Promise.resolve(jsonResponse([]));
    if (url.includes('/story/concept')) return Promise.resolve(jsonResponse(EMPTY_CONCEPT));
    if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(MANUSCRIPT));
    if (url.includes('/jobs'))
      return Promise.resolve(
        jsonResponse([{ id: 'j1', type: 'review', project_id: 'p1', status: 'queued' }]),
      );
    if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
    return Promise.resolve(
      jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }),
    );
  });
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function renderWorkspace() {
  return render(
    <MemoryRouter initialEntries={['/write/p1']}>
      <Routes>
        <Route path="/write/:id" element={<WorkspacePage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('WorkspacePage — the two-pane Desk shell', () => {
  it('renders a Galley pane and a Table pane', async () => {
    renderWorkspace();
    // The galley holds the manuscript editor.
    expect(await screen.findByTestId('bp-galley')).toBeInTheDocument();
    expect(await screen.findByTestId('bp-editor-slot')).toBeInTheDocument();
    // The table pane exists; once its transcript rehydrates (empty), it shows
    // the honest first-run state and a live composer (never a dead control).
    const table = await screen.findByTestId('bp-table');
    expect(table).toBeInTheDocument();
    await waitFor(() => expect(table).toHaveTextContent(/bring it to the table/i));
    // The composer is mounted and live.
    expect(within(table).getByRole('button', { name: /send/i })).toBeInTheDocument();
  });

  it('top bar shows the project title, a client-side word count, and a Library link', async () => {
    renderWorkspace();
    // Title lands once project meta resolves (the manuscript heading).
    expect(await screen.findByRole('heading', { name: 'Sample Story' })).toBeInTheDocument();
    // Word count is derived client-side from the loaded blocks
    // ("Hello world here" = 3 + "Foo bar" = 2 → 5).
    const meter = await screen.findByTestId('bp-wordcount');
    await waitFor(() => expect(meter).toHaveTextContent(/5\s+words/));
    // Phase 2 adds a session cost meter to the top bar (labeled money pill).
    const cost = await screen.findByTestId('bp-costmeter');
    expect(cost).toHaveTextContent(/\$/);
    // Library link.
    const back = await screen.findByRole('link', { name: /library/i });
    expect(back).toHaveAttribute('href', '/');
  });

  it('docks History behind a top-bar toggle with visible open/closed state', async () => {
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    // Closed by default — the history rail is not mounted.
    expect(screen.queryByTestId('bp-history-slot')).toBeNull();
    const toggle = screen.getByTestId('bp-history-toggle');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    // Open it — the docked history rail slides in, fully functional (empty state).
    fireEvent.click(toggle);
    const rail = await screen.findByTestId('bp-history-slot');
    expect(rail).toHaveTextContent(/History/);
    expect(rail).toHaveTextContent(/v1 will appear when you first save/);
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    // Close it again — a real control with visible state.
    fireEvent.click(toggle);
    await waitFor(() => expect(screen.queryByTestId('bp-history-slot')).toBeNull());
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
  });

  it('mounts the job tray keyed to the project', async () => {
    renderWorkspace();
    expect(await screen.findByTestId('bp-editor-slot')).toBeInTheDocument();
    // The tray renders (no jobs → collapsed pill); it lives bottom-left.
    expect(await screen.findByTestId('bp-job-tray')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// History dock — Manuscript · Concept scope switch (GW3.3 §6). One HistoryRail
// instance, re-keyed per {project, scope}, lists/diffs/restores either doc. The
// scope initializes from the galley's active doc when the dock opens; switching
// scope flips the galley to that doc (so the writer sees what they're about to
// restore) and re-keys the rail against the other version stream.
// ---------------------------------------------------------------------------
describe('History dock — Manuscript · Concept scope switch (GW3.3 §6)', () => {
  function deferred<T>() {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((r) => {
      resolve = r;
    });
    return { promise, resolve };
  }

  // A concept doc with a version to restore + its snapshot row.
  const CONCEPT_LIVE = {
    id: 'c1', project_id: 'p1', kind: 'concept', beats: [], source_session_ids: [],
    word_count: 3, updated_at: '2026-07-11T00:00:00.000Z',
    blocks: [{ id: 'cb1', type: 'paragraph', origin: 'writer', text: 'living concept text' }],
  };
  const CONCEPT_VERSION = {
    id: 'cv1', document_id: 'c1', project_id: 'p1', number: 1, name: 'Concept snapshot',
    kind: 'manual', word_count: 3, created_at: '2026-07-05T12:00:00.000Z',
  };
  const CONCEPT_RESTORED = {
    ...CONCEPT_LIVE,
    blocks: [{ id: 'cb1', type: 'paragraph', origin: 'writer', text: 'restored concept text' }],
    updated_at: '2026-07-11T01:00:00.000Z',
  };

  it('opens on the Manuscript scope by default and lists manuscript versions', async () => {
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    fireEvent.click(screen.getByTestId('bp-history-toggle'));
    expect(await screen.findByTestId('bp-hist-scope-manuscript')).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.getByTestId('bp-hist-scope-concept')).toHaveAttribute('aria-selected', 'false');
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/docs/manuscript/versions'),
        expect.anything(),
      ),
    );
  });

  it('initializes the scope from the galley activeDoc when the dock opens', async () => {
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    fireEvent.click(screen.getByTestId('bp-history-toggle'));
    expect(await screen.findByTestId('bp-hist-scope-concept')).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/docs/concept/versions'),
        expect.anything(),
      ),
    );
  });

  it('a read-only active doc opens the dock on the Manuscript scope', async () => {
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    fireEvent.click(screen.getByTestId('bp-galley-tab-letter'));
    fireEvent.click(screen.getByTestId('bp-history-toggle'));
    expect(await screen.findByTestId('bp-hist-scope-manuscript')).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('switching scope re-keys the rail and flips the galley to that doc', async () => {
    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    fireEvent.click(screen.getByTestId('bp-history-toggle'));
    await screen.findByTestId('bp-hist-scope-manuscript');
    fireEvent.click(screen.getByTestId('bp-hist-scope-concept'));
    // The galley followed (switchTo mounts + shows the doc about to be restored).
    expect(screen.getByTestId('bp-galley-tab-concept')).toHaveAttribute('aria-selected', 'true');
    // The re-keyed rail fetched the concept stream.
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/docs/concept/versions'),
        expect.anything(),
      ),
    );
  });

  it('concept restore: flushes, POSTs the concept restore, flips the galley to Concept, applies blocks', async () => {
    fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/table/cost'))
        return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
      if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/docs/concept/restore') && init?.method === 'POST')
        return Promise.resolve(jsonResponse(CONCEPT_RESTORED));
      if (url.includes('/docs/concept/versions')) return Promise.resolve(jsonResponse([CONCEPT_VERSION]));
      if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/story/concept')) return Promise.resolve(jsonResponse(CONCEPT_LIVE));
      if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(MANUSCRIPT));
      if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(
        jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');

    // Visit the concept (mount + load the editor), then park on a read-only tab
    // so the restore's galley flip is observable.
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    await waitFor(() => expect(document.body.textContent).toContain('living concept text'));
    fireEvent.click(screen.getByTestId('bp-galley-tab-letter'));

    fireEvent.click(screen.getByTestId('bp-history-toggle')); // opens on Manuscript scope
    fireEvent.click(await screen.findByTestId('bp-hist-scope-concept'));
    const row = await screen.findByTestId('bp-version-row'); // the concept's v1 (D8 closed)
    fireEvent.click(row);
    const restoreBtn = screen.getByRole('button', { name: /^restore/i });
    await waitFor(() => expect(restoreBtn).not.toBeDisabled()); // concept loaded → ready
    fireEvent.click(restoreBtn);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/docs/concept/restore'),
        expect.objectContaining({ method: 'POST' }),
      ),
    );
    // The galley flipped to the Concept (flushSync-before-apply, scope-aware).
    await waitFor(() =>
      expect(screen.getByTestId('bp-galley-tab-concept')).toHaveAttribute('aria-selected', 'true'),
    );
    // The restored blocks landed in the live concept editor.
    await waitFor(() => expect(document.body.textContent).toContain('restored concept text'));
    expect(document.body.textContent).not.toContain('living concept text');
  });

  it('Concept-scope Restore is disabled with a reason until the concept editor has loaded', async () => {
    const conceptGet = deferred<Response>();
    fetchMock = vi.fn((url: string) => {
      if (url.includes('/table/cost'))
        return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
      if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/docs/concept/versions')) return Promise.resolve(jsonResponse([CONCEPT_VERSION]));
      if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/story/concept')) return conceptGet.promise; // HELD OPEN
      if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(MANUSCRIPT));
      if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(
        jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    fireEvent.click(screen.getByTestId('bp-history-toggle')); // opens on Manuscript (activeDoc = manuscript)
    fireEvent.click(await screen.findByTestId('bp-hist-scope-concept')); // switchTo mounts the editor; GET pending
    fireEvent.click(await screen.findByTestId('bp-version-row'));
    const btn = screen.getByRole('button', { name: /^restore/i });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'The concept is still loading');

    await act(async () => {
      conceptGet.resolve(jsonResponse(CONCEPT_LIVE));
      await Promise.resolve();
    });
    await waitFor(() => expect(btn).not.toBeDisabled()); // onLoaded → ready
  });

  it('scope tabs are disabled while a restore is in flight', async () => {
    const restorePost = deferred<Response>();
    fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/table/cost'))
        return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
      if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/docs/concept/restore') && init?.method === 'POST')
        return restorePost.promise; // HELD OPEN
      if (url.includes('/docs/concept/versions')) return Promise.resolve(jsonResponse([CONCEPT_VERSION]));
      if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/story/concept')) return Promise.resolve(jsonResponse(CONCEPT_LIVE));
      if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(MANUSCRIPT));
      if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(
        jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    // Visit + load the concept so the restore is readiness-clear.
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    await waitFor(() => expect(document.body.textContent).toContain('living concept text'));

    fireEvent.click(screen.getByTestId('bp-history-toggle')); // activeDoc = concept → opens on Concept scope
    const row = await screen.findByTestId('bp-version-row');
    fireEvent.click(row);
    const restoreBtn = screen.getByRole('button', { name: /^restore/i });
    await waitFor(() => expect(restoreBtn).not.toBeDisabled());
    fireEvent.click(restoreBtn);

    // Restore POST is in flight → both scope tabs locked with the honest reason.
    await waitFor(() => expect(screen.getByTestId('bp-hist-scope-manuscript')).toBeDisabled());
    expect(screen.getByTestId('bp-hist-scope-concept')).toBeDisabled();
    expect(screen.getByTestId('bp-hist-scope-manuscript')).toHaveAttribute(
      'title',
      'A restore is in progress',
    );

    // Resolve the POST → the round-trip settles and the tabs re-enable.
    await act(async () => {
      restorePost.resolve(jsonResponse(CONCEPT_RESTORED));
      for (let i = 0; i < 15; i++) await Promise.resolve();
    });
    await waitFor(() => expect(screen.getByTestId('bp-hist-scope-concept')).not.toBeDisabled());
  });
});

// ---------------------------------------------------------------------------
// History restore while a non-manuscript tab is active (GW3 P1 Group J) — the
// galley must flip to the manuscript BEFORE blocks apply (TipTap position APIs
// throw under display:none — the live crash path).
// ---------------------------------------------------------------------------
describe('History restore flips the galley to the manuscript', () => {
  it('a restore fired from the Letter tab shows the manuscript first', async () => {
    const version = {
      id: 'v1', document_id: 'm1', project_id: 'p1', number: 1,
      name: 'Snapshot 1', kind: 'manual', word_count: 3, created_at: '2026-07-05T12:00:00.000Z',
    };
    fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/table/cost'))
        return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
      if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([version]));
      if (url.includes('/docs/manuscript/restore') && init?.method === 'POST')
        return Promise.resolve(jsonResponse({ ...MANUSCRIPT, updated_at: '2026-07-05T13:00:00.000Z' }));
      if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(MANUSCRIPT));
      if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }));
    });
    vi.stubGlobal('fetch', fetchMock);

    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');

    // Move to a non-manuscript tab.
    fireEvent.click(screen.getByTestId('bp-galley-tab-letter'));
    expect(screen.getByTestId('bp-galley-tab-letter')).toHaveAttribute('aria-selected', 'true');

    // Open History, select the version, restore it.
    fireEvent.click(screen.getByTestId('bp-history-toggle'));
    const row = await screen.findByTestId('bp-version-row');
    fireEvent.click(row);
    fireEvent.click(await screen.findByRole('button', { name: /restore/i }));

    // The galley flipped back to the manuscript (the crash-avoiding flip).
    await waitFor(() =>
      expect(screen.getByTestId('bp-galley-tab-manuscript')).toHaveAttribute('aria-selected', 'true'),
    );
  });
});

// ---------------------------------------------------------------------------
// Cross-project bleed (GW3 P1 Group A) — the replacement for the deleted
// `project_switch_resets_review_state_synchronously`. With DEFERRED api
// promises: start project A's review + concept fetches, switch to project B,
// then resolve A's promises LATE. A's review/letter/concept content must NEVER
// appear under B — the keyed WorkspaceBody remount + useGalleyDoc's per-request
// guard together make the bleed structurally impossible.
// ---------------------------------------------------------------------------
describe('project switch does not bleed project A state into project B', () => {
  function deferred<T>() {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((r) => {
      resolve = r;
    });
    return { promise, resolve };
  }

  const manuscript = (pid: string, text: string) => ({
    id: `m-${pid}`,
    project_id: pid,
    kind: 'manuscript',
    blocks: [{ id: `b-${pid}`, type: 'paragraph', text, origin: 'writer' }],
    version_count: 0,
    word_count: 2,
    updated_at: '2026-07-05T12:00:00.000Z',
  });

  const emptyConcept = (pid: string) => ({
    id: `c-${pid}`,
    project_id: pid,
    kind: 'concept',
    blocks: [],
    beats: [],
    source_session_ids: [],
    word_count: 0,
    updated_at: '2026-07-11T00:00:00.000Z',
  });

  function Nav() {
    const navigate = useNavigate();
    return (
      <button type="button" data-testid="go-b" onClick={() => navigate('/write/pB')}>
        go B
      </button>
    );
  }

  it('late A review + concept never render under B', async () => {
    // A's slow paths — held open across the switch.
    const aReviews = deferred<Response>();
    const aReview = deferred<Response>();
    const aConcept = deferred<Response>();

    const A_LETTER = 'AAA_LETTER_BLEED';
    const A_CONCEPT = 'AAA_CONCEPT_BLEED';

    fetchMock = vi.fn((url: string) => {
      // --- project A slow surfaces (resolved manually, late) ---
      if (url.includes('/projects/pA/reviews/rA')) return aReview.promise;
      if (url.includes('/projects/pA/reviews')) return aReviews.promise;
      if (url.includes('/projects/pA/story/concept')) return aConcept.promise;
      // --- project B: everything resolves immediately (empty / honest) ---
      if (url.includes('/projects/pB/reviews')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/projects/pB/story/concept'))
        return Promise.resolve(jsonResponse(emptyConcept('pB')));
      // --- shared, immediate ---
      if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/projects/pA/manuscript'))
        return Promise.resolve(jsonResponse(manuscript('pA', 'ALPHA manuscript')));
      if (url.includes('/projects/pB/manuscript'))
        return Promise.resolve(jsonResponse(manuscript('pB', 'BETA manuscript')));
      if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/projects/pA'))
        return Promise.resolve(jsonResponse({ id: 'pA', title: 'Project A', story_type: 'short_story' }));
      return Promise.resolve(
        jsonResponse({ id: 'pB', title: 'Project B', story_type: 'short_story' }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/write/pA']}>
        <Nav />
        <Routes>
          <Route path="/write/:id" element={<WorkspacePage />} />
        </Routes>
      </MemoryRouter>,
    );

    // A is up; open its Concept tab so getConcept(pA) is in flight (deferred).
    // The concept is now a DocEditor: while its GET is pending the shell shows the
    // core skeleton (bp-concept-editor-skeleton), the successor to the retired
    // ConceptGalleyDoc's bp-concept-loading.
    expect(await screen.findByRole('heading', { name: 'Project A' })).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    expect(await screen.findByTestId('bp-concept-editor-skeleton')).toBeInTheDocument();

    // Switch to B — WorkspaceBody remounts on the key change.
    fireEvent.click(screen.getByTestId('go-b'));
    expect(await screen.findByRole('heading', { name: 'Project B' })).toBeInTheDocument();

    // Now resolve ALL of A's held promises, LATE.
    await act(async () => {
      aReviews.resolve(jsonResponse([{ id: 'rA', version_number: 1, status: 'complete', depth: 'standard', severity_counts: {} }]));
      aReview.resolve(
        jsonResponse({
          id: 'rA', project_id: 'pA', version_number: 1, depth: 'standard', persona: 'The Editor',
          letter_md: A_LETTER, scorecard: [], status: 'complete', job_id: 'jA', anchored: [], general_notes: [],
        }),
      );
      aConcept.resolve(
        jsonResponse({
          ...emptyConcept('pA'),
          blocks: [{ id: 'ba', type: 'paragraph', origin: 'writer', text: A_CONCEPT }],
        }),
      );
      await Promise.resolve();
    });

    // A's late content never appears under B.
    await waitFor(() => {
      expect(document.body.textContent).not.toContain(A_LETTER);
      expect(document.body.textContent).not.toContain(A_CONCEPT);
      expect(screen.queryByRole('heading', { name: 'Project A' })).toBeNull();
    });
    // And B is honestly present (its manuscript, not A's).
    expect(document.body.textContent).toContain('BETA manuscript');
    expect(document.body.textContent).not.toContain('ALPHA manuscript');
  });
});

// ---------------------------------------------------------------------------
// Concept-first entry for a fresh project (GW3 P6 A2) — a brand-new (empty)
// manuscript opens the galley on the CONCEPT doc so the writer starts there;
// an existing manuscript keeps today's default (manuscript). The flip is a
// post-load decision (no synchronous emptiness signal at mount): the editor
// fires onLoaded(isEmpty) once its load resolves, and the flip runs ONLY when
// isEmpty AND the writer hasn't manually switched tabs during the load.
// ---------------------------------------------------------------------------
describe('Concept-first entry for a fresh project', () => {
  function deferred<T>() {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((r) => {
      resolve = r;
    });
    return { promise, resolve };
  }

  const EMPTY_MS = {
    id: 'm1', project_id: 'p1', kind: 'manuscript',
    blocks: [] as unknown[], version_count: 0, word_count: 0,
    updated_at: '2026-07-05T12:00:00.000Z',
  };
  const EMPTY_CONCEPT = {
    id: 'c1', project_id: 'p1', kind: 'concept', blocks: [], beats: [],
    source_session_ids: [], word_count: 0, updated_at: '2026-07-11T00:00:00.000Z',
  };

  it('empty manuscript → flips to Concept once the load resolves', async () => {
    fetchMock = vi.fn((url: string) => {
      if (url.includes('/table/cost'))
        return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
      if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
      // versions BEFORE manuscript — /docs/manuscript/versions also contains /manuscript.
      if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/manuscript')) return Promise.resolve(jsonResponse(EMPTY_MS));
      if (url.includes('/story/concept')) return Promise.resolve(jsonResponse(EMPTY_CONCEPT));
      if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(
        jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    // The empty manuscript reports isEmpty → the galley opens on the Concept doc.
    await waitFor(() =>
      expect(screen.getByTestId('bp-galley-tab-concept')).toHaveAttribute('aria-selected', 'true'),
    );
  });

  it('non-empty manuscript → stays on the default (manuscript)', async () => {
    fetchMock = vi.fn((url: string) => {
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

    renderWorkspace();
    await screen.findByTestId('bp-editor-slot');
    // Wait for the load to resolve (the word meter lights from the 5 loaded
    // words) — the same moment onLoaded(false) fires, so the flip had its chance.
    await waitFor(() =>
      expect(screen.getByTestId('bp-wordcount')).toHaveTextContent(/5\s+words/),
    );
    // No flip: the manuscript is still the active tab, Concept is not selected.
    expect(screen.getByTestId('bp-galley-tab-manuscript')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('bp-galley-tab-concept')).toHaveAttribute('aria-selected', 'false');
  });

  it('a manual tab switch during load is NOT overridden by the concept flip', async () => {
    const msGet = deferred<Response>();
    fetchMock = vi.fn((url: string) => {
      if (url.includes('/table/cost'))
        return Promise.resolve(jsonResponse({ total_usd: 0, ai_calls: 0 }));
      if (url.includes('/table/turns')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/docs/manuscript/versions')) return Promise.resolve(jsonResponse([]));
      // The manuscript GET is HELD OPEN so we can switch tabs mid-load.
      if (url.includes('/manuscript')) return msGet.promise;
      if (url.includes('/story/concept')) return Promise.resolve(jsonResponse(EMPTY_CONCEPT));
      if (url.includes('/jobs')) return Promise.resolve(jsonResponse([]));
      if (url.includes('/reviews')) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(
        jsonResponse({ id: 'p1', title: 'Sample Story', story_type: 'short_story' }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    renderWorkspace();
    // The tabs render before the (held) manuscript load resolves.
    await screen.findByTestId('bp-galley-tab-letter');
    // Manual switch to the Letter tab BEFORE the empty manuscript load lands.
    fireEvent.click(screen.getByTestId('bp-galley-tab-letter'));
    expect(screen.getByTestId('bp-galley-tab-letter')).toHaveAttribute('aria-selected', 'true');

    // Now resolve the (empty) manuscript — the concept-first flip must NOT fire
    // because the writer already chose a tab during the load.
    await act(async () => {
      msGet.resolve(jsonResponse(EMPTY_MS));
      await Promise.resolve();
    });

    expect(screen.getByTestId('bp-galley-tab-letter')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('bp-galley-tab-concept')).toHaveAttribute('aria-selected', 'false');
  });
});

// ---------------------------------------------------------------------------
// Import audit (route-audit-style): the retired rail components are gone and no
// source file imports them. Mirrors the import.meta.glob raw-scan pattern in
// workspace/__tests__/routeAudit.test.tsx.
// ---------------------------------------------------------------------------
describe('rail stack retired — no source imports the deleted rails', () => {
  const RAW = import.meta.glob('../../**/*.{ts,tsx}', {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>;

  const RETIRED = ['ReviewRail', 'CanonRail', 'StoryRail', 'JazzRail', 'JazzRoom', 'VoiceRail'];

  it('the six rail component + test modules no longer resolve', () => {
    for (const name of RETIRED) {
      expect(`../../workspace/${name}.tsx` in RAW).toBe(false);
      expect(`../../workspace/__tests__/${name}.test.tsx` in RAW).toBe(false);
    }
  });

  it('no module imports any retired rail', () => {
    // Match import/dynamic-import SPECIFIERS only (not prose in comments):
    //   import ... from './ReviewRail'   |   import('./JazzRoom')
    const importRe = new RegExp(
      String.raw`(?:from|import)\s*\(?\s*['"][^'"]*\/(` + RETIRED.join('|') + String.raw`)['"]`,
    );
    const offenders = Object.entries(RAW)
      .filter(([, src]) => importRe.test(src))
      .map(([k]) => k);
    expect(offenders).toEqual([]);
  });
});
