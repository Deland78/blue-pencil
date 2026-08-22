/**
 * Task 6 — LibraryPage. Verifies the standing-rule states (loading skeleton,
 * plain-words error + retry, empty "Start a project") and that cards route by
 * `story_type`: short-form → /write/:id, everything else → legacy /projects/:id.
 * `fetch` is mocked throughout.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useParams } from 'react-router-dom';
import { LibraryPage } from '../LibraryPage';
import { projectHref, cardMetaLabel, sortProjectsByRecency, formLabel } from '../projectFormat';
import type { ProjectMeta } from '../api';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function renderLibrary() {
  return render(
    <MemoryRouter>
      <LibraryPage />
    </MemoryRouter>,
  );
}

const shortStory: ProjectMeta = {
  id: 'ss1',
  title: 'Sample Story',
  story_type: 'short_story',
  description: 'A sealed room, a kill switch, twelve hours.',
};
const novel: ProjectMeta = {
  id: 'nv1',
  title: 'The Long Winter',
  story_type: 'novel',
  chapters: [{ content: 'one two three four five' }],
};

describe('LibraryPage states', () => {
  it('shows skeleton cards while loading', () => {
    fetchMock.mockReturnValue(new Promise<Response>(() => { /* never resolves */ }));
    renderLibrary();
    expect(screen.getByTestId('bp-lib-skeleton')).toBeInTheDocument();
  });

  it('shows a plain-words error with a working retry', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500));
    renderLibrary();

    expect(await screen.findByRole('alert')).toHaveTextContent(/library didn't load/i);
    expect(screen.getByText('boom')).toBeInTheDocument();

    // Retry now succeeds -> cards render.
    fetchMock.mockResolvedValueOnce(jsonResponse([shortStory]));
    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    expect(await screen.findByRole('link', { name: /Sample Story/i })).toBeInTheDocument();
  });

  it('shows the empty state with a single create-and-go control (no /projects/new)', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([]));
    renderLibrary();

    // The empty state's one create control is a button, not a dead link to the
    // retired new-project form.
    const cta = await screen.findByTestId('bp-lib-empty-draft');
    expect(cta.tagName).toBe('BUTTON');
    expect(cta).toHaveTextContent(/start a project/i);

    // Exactly one create control in the empty state, and nothing on the page
    // targets the legacy /projects/new form.
    expect(screen.getAllByTestId('bp-lib-empty-draft')).toHaveLength(1);
    expect(document.querySelector('a[href="/projects/new"]')).toBeNull();
  });

  // P2c — the HTTP-status fallback must never reach the UI as a raw string.
  it('a 500 with no JSON detail surfaces a human message, never "status 500"', async () => {
    // A non-JSON body makes response.json() throw → detail stays undefined, so
    // the error message falls through to the human default.
    fetchMock.mockResolvedValueOnce(new Response('Internal Server Error', { status: 500 }));
    renderLibrary();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/something went wrong talking to the server/i);
    expect(alert.textContent).not.toMatch(/status 500/i);
  });
});

// P2a — the empty state's secondary "start a fresh draft" action creates a
// scratch short_story project and drops the writer into the workspace.
function WriteProbe() {
  const { id } = useParams();
  return <div data-testid="write-probe">write:{id}</div>;
}

describe('LibraryPage empty-state fresh-draft scratch project', () => {
  it('creates a short_story project and navigates to /write/:id', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([])); // empty project list
    fetchMock.mockResolvedValueOnce(jsonResponse({ id: 'draft1', story_type: 'short_story' }));

    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route path="/" element={<LibraryPage />} />
          <Route path="/write/:id" element={<WriteProbe />} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByTestId('bp-lib-empty-draft'));

    // Landed in the workspace for the freshly-created project...
    expect(await screen.findByTestId('write-probe')).toHaveTextContent('write:draft1');

    // ...via a POST /projects/ (trailing slash — hits the route directly, no
    // 307 redirect) with the proven-valid short_story body shape.
    const postCall = fetchMock.mock.calls.find(
      ([, opts]) => (opts as RequestInit | undefined)?.method === 'POST',
    );
    expect(postCall).toBeTruthy();
    expect(String(postCall![0])).toMatch(/\/projects\/$/);
    const body = JSON.parse((postCall![1] as RequestInit).body as string);
    expect(body).toMatchObject({
      title: 'Untitled draft',
      genre: ['fiction'],
      target_audience: 'adult',
      description: 'Started from a fresh draft.',
      story_type: 'short_story',
      total_word_count_min: 1000,
      total_word_count_max: 15000,
    });
  });

  it('shows a human error (not a raw status) when the scratch create fails', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([])); // empty project list
    fetchMock.mockResolvedValueOnce(new Response('nope', { status: 500 })); // create fails, no JSON detail

    renderLibrary();

    const draftBtn = await screen.findByTestId('bp-lib-empty-draft');
    fireEvent.click(draftBtn);

    // While the create is in flight the control is disabled (no double-fire)...
    expect(draftBtn).toBeDisabled();

    const err = await screen.findByTestId('bp-lib-empty-draft-error');
    expect(err).toHaveTextContent(/something went wrong talking to the server/i);
    expect(err.textContent).not.toMatch(/status 500/i);
    // ...and the control is usable again once the failure surfaces.
    await waitFor(() => expect(draftBtn).not.toBeDisabled());
  });
});

// A1 — the header "+ New project" button is a create-and-go control: it creates
// the same scratch short_story project and drops the writer into the workspace,
// with no dead /projects/new form in between.
describe('LibraryPage header "+ New project" create-and-go', () => {
  it('creates a short_story project and navigates, disabling itself in flight', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([shortStory])); // non-empty list
    fetchMock.mockResolvedValueOnce(jsonResponse({ id: 'hdr1', story_type: 'short_story' }));

    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route path="/" element={<LibraryPage />} />
          <Route path="/write/:id" element={<WriteProbe />} />
        </Routes>
      </MemoryRouter>,
    );

    const headerBtn = await screen.findByTestId('bp-lib-new-project');
    fireEvent.click(headerBtn);

    // Disabled while the create is in flight (no double-fire)...
    expect(headerBtn).toBeDisabled();

    // ...then landed in the workspace for the freshly-created project...
    expect(await screen.findByTestId('write-probe')).toHaveTextContent('write:hdr1');

    // ...via a POST /projects/ carrying the proven-valid short_story body shape.
    const postCall = fetchMock.mock.calls.find(
      ([, opts]) => (opts as RequestInit | undefined)?.method === 'POST',
    );
    expect(postCall).toBeTruthy();
    expect(String(postCall![0])).toMatch(/\/projects\/$/);
    const body = JSON.parse((postCall![1] as RequestInit).body as string);
    expect(body).toMatchObject({
      title: 'Untitled draft',
      genre: ['fiction'],
      target_audience: 'adult',
      description: 'Started from a fresh draft.',
      story_type: 'short_story',
      total_word_count_min: 1000,
      total_word_count_max: 15000,
    });
  });

  it('surfaces a human error near the header button when the create fails', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([shortStory])); // non-empty list
    fetchMock.mockResolvedValueOnce(new Response('nope', { status: 500 })); // create fails

    renderLibrary();

    const headerBtn = await screen.findByTestId('bp-lib-new-project');
    fireEvent.click(headerBtn);
    expect(headerBtn).toBeDisabled();

    const err = await screen.findByTestId('bp-lib-new-project-error');
    expect(err).toHaveTextContent(/something went wrong talking to the server/i);
    expect(err.textContent).not.toMatch(/status 500/i);
    // Origin isolation: a header-button failure shows ONLY at the header, never
    // also at the grid slip (no duplicate role="alert" announcement).
    expect(screen.queryByTestId('bp-lib-grid-draft-error')).toBeNull();
    // Button returns to enabled so the writer can retry.
    await waitFor(() => expect(headerBtn).not.toBeDisabled());
  });

  it('surfaces the create error near the GRID + button too (the header slip is off-screen on a long grid)', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([shortStory])); // populated grid
    fetchMock.mockResolvedValueOnce(new Response('nope', { status: 500 })); // create fails

    renderLibrary();

    const gridBtn = await screen.findByTestId('bp-lib-grid-new');
    fireEvent.click(gridBtn);

    // The error renders beside the grid button, not only at the top-of-page header.
    const err = await screen.findByTestId('bp-lib-grid-draft-error');
    expect(err).toHaveTextContent(/couldn.t start a project/i);
    expect(err.textContent).not.toMatch(/status 500/i);
    // Origin isolation: a grid-button failure shows ONLY at the grid, never also
    // at the header slip (no duplicate role="alert" announcement).
    expect(screen.queryByTestId('bp-lib-new-project-error')).toBeNull();
  });
});

describe('LibraryPage card routing by story_type', () => {
  it('routes every card to the manuscript workspace — the legacy view is gone', async () => {
    // A legacy long-form doc normally can't reach the Library (the backend skips
    // it), but even if one is injected its card must open the ONLY surviving view
    // (/write/:id), never the deleted /projects/:id route (a dead control).
    fetchMock.mockResolvedValueOnce(jsonResponse([shortStory, novel]));
    renderLibrary();

    const shortLink = await screen.findByRole('link', { name: /Sample Story/i });
    expect(shortLink).toHaveAttribute('href', '/write/ss1');

    const novelLink = screen.getByRole('link', { name: /The Long Winter/i });
    expect(novelLink).toHaveAttribute('href', '/write/nv1');
  });

  it('renders the form badge and a word-count line on each card', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([shortStory]));
    renderLibrary();

    await screen.findByRole('link', { name: /Sample Story/i });
    expect(screen.getByText('Short story')).toBeInTheDocument();
    // The card no longer sums legacy chapter content (retired GW3 P6 B1); with no
    // configured target range this project shows the honest "Not started".
    expect(screen.getByText('Not started')).toBeInTheDocument();
  });

  it('New-project entries are create-and-go buttons, not /projects/new links', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([shortStory]));
    renderLibrary();

    await screen.findByRole('link', { name: /Sample Story/i });

    // No dead link to the retired new-project form remains anywhere.
    expect(document.querySelector('a[href="/projects/new"]')).toBeNull();

    // Both the header CTA and the grid "+" tile are create-and-go buttons.
    const newButtons = screen.getAllByRole('button', { name: /new project/i });
    expect(newButtons.length).toBeGreaterThanOrEqual(2);
    newButtons.forEach((btn) => expect(btn.tagName).toBe('BUTTON'));
  });
});

describe('LibraryPage pure helpers', () => {
  it('projectHref always opens the workspace — the legacy /projects/:id view is gone', () => {
    expect(projectHref({ id: 'a', story_type: 'short_story' })).toBe('/write/a');
    expect(projectHref({ id: 'b', story_type: 'flash_fiction' })).toBe('/write/b');
    // The legacy chapter view at /projects/:id was deleted (B2), so there is no
    // other destination: a legacy/absent story_type opens the only surviving view
    // rather than a dead route that bounces to the library.
    expect(projectHref({ id: 'c', story_type: 'novel' })).toBe('/write/c');
    expect(projectHref({ id: 'd' })).toBe('/write/d');
  });

  it('formLabel falls back to a short story for an absent/unknown story_type', () => {
    expect(formLabel(undefined)).toBe('Short story');
    expect(formLabel('novel')).toBe('Short story'); // retired long form → fallback
    expect(formLabel('flash_fiction')).toBe('Flash fiction');
  });

  it('cardMetaLabel shows the live word count + edit date, or "Not started" (GW3.6 slice 4)', () => {
    // Nothing written yet → "Not started" (date appended when known).
    expect(cardMetaLabel({ id: 'x' })).toBe('Not started');
    expect(cardMetaLabel({ id: 'x2', last_edited_at: '2026-07-24T09:00:00Z' }))
      .toMatch(/^Not started · /);
    // Written → "N words · edited <date>". Assert the count + shape, not the
    // locale-formatted date text.
    const label = cardMetaLabel({ id: 'y', word_count: 12430, last_edited_at: '2026-07-24T09:00:00Z' });
    expect(label).toMatch(/^12,430 words · edited /);
    // 1 word is singular; no edit date → just the count.
    expect(cardMetaLabel({ id: 'z', word_count: 1 })).toBe('1 word');
  });

  it('sortProjectsByRecency orders most-recently-edited first, without mutating input', () => {
    const input: ProjectMeta[] = [
      { id: 'old', last_edited_at: '2026-07-01T00:00:00Z' },
      { id: 'new', last_edited_at: '2026-07-25T00:00:00Z' },
      { id: 'mid', updated_at: '2026-07-10T00:00:00Z' }, // falls back to updated_at
    ];
    const sorted = sortProjectsByRecency(input);
    expect(sorted.map((p) => p.id)).toEqual(['new', 'mid', 'old']);
    // input is untouched
    expect(input.map((p) => p.id)).toEqual(['old', 'new', 'mid']);
  });
});
