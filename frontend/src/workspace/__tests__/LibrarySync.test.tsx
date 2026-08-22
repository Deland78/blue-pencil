/**
 * GW 3.7 PR2 — Library Export/Import controls.
 *
 * Verifies the per-story `.gwstory` controls on the Library: a card overflow
 * menu "Export story" that triggers a download, and a top-level "Import story"
 * button whose picker POSTs the parsed file and toasts the outcome
 * (version_added / story_created / no_change), plus error toasts on a 422 and on
 * a generic failure. No dead controls; a loading state while importing.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { LibraryPage } from '../LibraryPage';
import type { ProjectMeta } from '../api';

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

const shortStory: ProjectMeta = {
  id: 'ss1',
  title: 'Sample Story',
  story_type: 'short_story',
  description: 'A sealed room.',
};

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
  // jsdom's Blob lacks the standard .text() promise — polyfill it via FileReader.
  if (typeof Blob.prototype.text !== 'function') {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (Blob.prototype as any).text = function (this: Blob) {
      return new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(reader.error);
        reader.readAsText(this);
      });
    };
  }
  URL.createObjectURL = vi.fn(() => 'blob:mock');
  URL.revokeObjectURL = vi.fn();
  // jsdom anchor.click() would warn about unimplemented navigation — no-op it.
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Mount the Library with the project list already loaded. */
async function renderLoaded() {
  fetchMock.mockImplementation((url: string) => {
    if (String(url).endsWith('/projects')) return Promise.resolve(jsonResponse([shortStory]));
    return Promise.resolve(jsonResponse([]));
  });
  render(<MemoryRouter><LibraryPage /></MemoryRouter>);
  await screen.findByRole('link', { name: /Sample Story/i });
}

function importFile(json: unknown): File {
  return new File([JSON.stringify(json)], 'story.gwstory', { type: 'application/json' });
}

describe('Library export control', () => {
  it('exports a story via the card overflow menu (downloads a .gwstory)', async () => {
    await renderLoaded();

    // The card carries an actions menu; opening it reveals "Export story".
    fireEvent.click(screen.getByTestId('bp-card-menu-ss1'));
    const exportBtn = await screen.findByTestId('bp-card-export-ss1');

    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        { format: 'gwstory', project: { id: 'ss1', title: 'Sample Story' } },
        200,
        { 'Content-Disposition': 'attachment; filename="sample-story-2026-07-26.gwstory"' },
      ),
    );
    fireEvent.click(exportBtn);

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => String(u).includes('/documents/ss1/export'));
      expect(call).toBeTruthy();
    });
    // A blob URL was minted for the download.
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
  });

  it('toasts a human error when the export fails (404)', async () => {
    await renderLoaded();
    fireEvent.click(screen.getByTestId('bp-card-menu-ss1'));
    const exportBtn = await screen.findByTestId('bp-card-export-ss1');

    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Story not found' }, 404));
    fireEvent.click(exportBtn);

    const toast = await screen.findByTestId('bp-lib-toast');
    expect(toast).toHaveTextContent(/story not found/i);
  });
});

describe('Library import control', () => {
  it('imports a file and toasts "Imported as v{n}" on version_added', async () => {
    await renderLoaded();

    fetchMock.mockResolvedValueOnce(
      jsonResponse({ action: 'version_added', project_id: 'ss1', version_number: 4 }),
    );
    fireEvent.change(screen.getByTestId('bp-lib-import-input'), {
      target: { files: [importFile({ format: 'gwstory', format_version: 1 })] },
    });

    const toast = await screen.findByTestId('bp-lib-toast');
    expect(toast).toHaveTextContent(/imported as v4 — open history/i);
    // POSTed to the import endpoint.
    const call = fetchMock.mock.calls.find(
      ([u, o]) => String(u).includes('/documents/import') && (o as RequestInit)?.method === 'POST',
    );
    expect(call).toBeTruthy();
  });

  it('toasts "Story imported" and refreshes the Library on story_created', async () => {
    await renderLoaded();

    let listCalls = 0;
    fetchMock.mockImplementation((url: string, opts?: RequestInit) => {
      if (String(url).includes('/documents/import') && opts?.method === 'POST') {
        return Promise.resolve(jsonResponse({ action: 'story_created', project_id: 'new1' }));
      }
      if (String(url).endsWith('/projects')) {
        listCalls += 1;
        return Promise.resolve(jsonResponse([shortStory]));
      }
      return Promise.resolve(jsonResponse([]));
    });

    fireEvent.change(screen.getByTestId('bp-lib-import-input'), {
      target: { files: [importFile({ format: 'gwstory', format_version: 1 })] },
    });

    expect(await screen.findByTestId('bp-lib-toast')).toHaveTextContent(/story imported/i);
    // The Library re-fetched so the new story can appear.
    await waitFor(() => expect(listCalls).toBeGreaterThanOrEqual(1));
  });

  it('toasts "Already up to date" on no_change', async () => {
    await renderLoaded();
    fetchMock.mockResolvedValueOnce(jsonResponse({ action: 'no_change', project_id: 'ss1' }));
    fireEvent.change(screen.getByTestId('bp-lib-import-input'), {
      target: { files: [importFile({ format: 'gwstory', format_version: 1 })] },
    });
    expect(await screen.findByTestId('bp-lib-toast')).toHaveTextContent(/already up to date/i);
  });

  it('toasts the readable 422 message on a bad file', async () => {
    await renderLoaded();
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ detail: 'Unrecognized file — this is not a .gwstory export.' }, 422),
    );
    fireEvent.change(screen.getByTestId('bp-lib-import-input'), {
      target: { files: [importFile({ format: 'nope' })] },
    });
    expect(await screen.findByTestId('bp-lib-toast')).toHaveTextContent(/not a .gwstory export/i);
  });

  it('toasts a distinct generic-failure line on a 500 (no detail)', async () => {
    await renderLoaded();
    fetchMock.mockResolvedValueOnce(new Response('boom', { status: 500 }));
    fireEvent.change(screen.getByTestId('bp-lib-import-input'), {
      target: { files: [importFile({ format: 'gwstory', format_version: 1 })] },
    });
    expect(await screen.findByTestId('bp-lib-toast')).toHaveTextContent(/import failed — try again/i);
  });

  it('disables the Import button while an import is in flight (loading state)', async () => {
    await renderLoaded();

    let resolveImport: (r: Response) => void = () => {};
    fetchMock.mockReturnValueOnce(new Promise<Response>((res) => { resolveImport = res; }));

    const importBtn = screen.getByTestId('bp-lib-import');
    fireEvent.change(screen.getByTestId('bp-lib-import-input'), {
      target: { files: [importFile({ format: 'gwstory', format_version: 1 })] },
    });

    await waitFor(() => expect(importBtn).toBeDisabled());
    expect(importBtn).toHaveTextContent(/importing/i);

    resolveImport(jsonResponse({ action: 'no_change', project_id: 'ss1' }));
    await waitFor(() => expect(importBtn).not.toBeDisabled());
  });
});
