/**
 * Task 8 — HistoryRail.
 *
 * The rail lists versions (newest first), diffs any two, and restores a single
 * one. The first four tests exercise the rail in isolation with the api module
 * mocked and the editor bridge (flushEditor / applyRestoredBlocks) faked. The
 * fifth wires the REAL ManuscriptEditor to the rail through the imperative
 * handle to prove the never-rewrite restore constraint: a pending autosave
 * timer must be flushed BEFORE the restore POST and must never fire a stale PUT
 * of the pre-restore doc afterwards.
 */
import { describe, it, expect, beforeEach, afterEach, vi, type Mock } from 'vitest';
import { render, screen, act, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { createRef, useRef } from 'react';
import { Editor } from '@tiptap/core';
import { HistoryRail } from '../HistoryRail';
import { ManuscriptEditor, type ManuscriptEditorHandle } from '../ManuscriptEditor';
import { ManuscriptApiError } from '../api';
import type { Block } from '../blocks';
import type { Manuscript, VersionSummary, DocVersion, DiffOp } from '../api';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    getManuscript: vi.fn(),
    saveBlocks: vi.fn(),
    listVersions: vi.fn(),
    getVersion: vi.fn(),
    diffVersions: vi.fn(),
    restoreVersion: vi.fn(),
  };
});

const getManuscript = vi.mocked(api.getManuscript);
const saveBlocks = vi.mocked(api.saveBlocks);
const listVersions = vi.mocked(api.listVersions);
const getVersion = vi.mocked(api.getVersion);
const diffVersions = vi.mocked(api.diffVersions);
const restoreVersion = vi.mocked(api.restoreVersion);

// ---- factories ------------------------------------------------------------

function manuscript(blocks: Block[]): Manuscript {
  return {
    id: 'm1',
    project_id: 'p1',
    kind: 'manuscript',
    blocks,
    version_count: blocks.length,
    word_count: 0,
    updated_at: new Date().toISOString(),
  };
}

function version(over: Partial<VersionSummary> = {}): VersionSummary {
  return {
    id: `v${over.number ?? 1}`,
    document_id: 'm1',
    project_id: 'p1',
    number: 1,
    name: 'Snapshot',
    kind: 'manual',
    word_count: 120,
    created_at: '2026-07-01T10:00:00.000Z',
    ...over,
  };
}

function docVersion(over: Partial<DocVersion> = {}): DocVersion {
  return { ...version(over), blocks: [], ...over };
}

function block(text: string, origin: Block['origin'] = 'writer'): Block {
  return { id: `b-${text.slice(0, 6)}`, type: 'paragraph', origin, text };
}

/** The blocks argument of the Nth (0-based) saveBlocks call. */
function savedBlocks(n: number): Block[] {
  return saveBlocks.mock.calls[n][1] as Block[];
}

// ---- isolated rail tests --------------------------------------------------

describe('HistoryRail', () => {
  // Typed to the HistoryRailProps signatures so they assign cleanly below.
  let flushEditor: Mock<() => Promise<boolean>>;
  let applyRestoredBlocks: Mock<(blocks: Block[]) => void>;
  let acquireEditorFreeze: Mock<() => void>;
  let releaseEditorFreeze: Mock<() => void>;

  beforeEach(() => {
    // flush resolves TRUE = "current state is on the server"; restore may proceed.
    flushEditor = vi.fn<() => Promise<boolean>>().mockResolvedValue(true);
    applyRestoredBlocks = vi.fn<(blocks: Block[]) => void>();
    acquireEditorFreeze = vi.fn<() => void>();
    releaseEditorFreeze = vi.fn<() => void>();
    saveBlocks.mockResolvedValue(manuscript([]));
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  function renderRail() {
    return render(
      <HistoryRail
        projectId="p1"
        doc="manuscript"
        flushEditor={flushEditor}
        applyRestoredBlocks={applyRestoredBlocks}
        acquireEditorFreeze={acquireEditorFreeze}
        releaseEditorFreeze={releaseEditorFreeze}
      />,
    );
  }

  it('renders_versions_newest_first', async () => {
    // Returned oldest-first on purpose: the rail must present newest-first.
    listVersions.mockResolvedValue([
      version({ number: 1, name: 'First draft' }),
      version({ number: 2, name: 'Second pass' }),
    ]);
    renderRail();

    const rows = await screen.findAllByTestId('bp-version-row');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Second pass');
    expect(rows[1]).toHaveTextContent('First draft');
    // Kind badge label maps manual -> "snapshot".
    expect(rows[0]).toHaveTextContent(/snapshot/i);
  });

  it('diff_view_shows_add_del_ops', async () => {
    listVersions.mockResolvedValue([
      version({ number: 2, name: 'Second pass' }),
      version({ number: 1, name: 'First draft' }),
    ]);
    const ops: DiffOp[] = [
      { op: 'same', text: 'The manuscript is ', origin: 'writer' },
      { op: 'del', text: 'unfinished', origin: 'writer' },
      { op: 'add', text: 'complete', origin: 'ai_draft' },
    ];
    diffVersions.mockResolvedValue(ops);

    renderRail();
    const rows = await screen.findAllByTestId('bp-version-row');
    // Select both versions -> diff view. Click order shouldn't matter.
    fireEvent.click(rows[1]); // v1 (older)
    fireEvent.click(rows[0]); // v2 (newer)

    // from = older, to = newer regardless of click order.
    await waitFor(() => expect(diffVersions).toHaveBeenCalledWith('p1', 1, 2, 'manuscript'));

    const del = await screen.findByText('unfinished');
    expect(del).toHaveClass('bp-diff-del');
    const add = screen.getByText('complete');
    expect(add).toHaveClass('bp-diff-add');
    expect(add).toHaveAttribute('data-origin', 'ai_draft');
    // testing-library normalizes trailing whitespace, so match without it.
    expect(screen.getByText('The manuscript is', { exact: false })).toHaveClass('bp-diff-same');
  });

  it('restore_calls_endpoint_and_refetches', async () => {
    listVersions
      .mockResolvedValueOnce([
        version({ number: 2, name: 'Second pass' }),
        version({ number: 1, name: 'First draft' }),
      ])
      // After restore the list grows by one — visible never-rewrite proof.
      .mockResolvedValueOnce([
        version({ number: 3, name: 'Restored from First draft', kind: 'restore' }),
        version({ number: 2, name: 'Second pass' }),
        version({ number: 1, name: 'First draft' }),
      ]);
    const restoredBlocks = [block('restored prose')];
    restoreVersion.mockResolvedValue(manuscript(restoredBlocks));

    renderRail();
    const rows = await screen.findAllByTestId('bp-version-row');
    fireEvent.click(rows[1]); // select v1 (single selection)

    const restoreBtn = screen.getByRole('button', { name: /^restore/i });
    await waitFor(() => expect(restoreBtn).not.toBeDisabled());
    fireEvent.click(restoreBtn);

    await waitFor(() => expect(restoreVersion).toHaveBeenCalledWith('p1', 1, 'manuscript'));
    // Flush precedes the POST (leg 1 of the never-rewrite constraint).
    expect(flushEditor.mock.invocationCallOrder[0]).toBeLessThan(
      restoreVersion.mock.invocationCallOrder[0],
    );
    // The updated manuscript's blocks are handed to the editor (leg 2), with
    // the fresh staleness token threaded through (J8-residual).
    expect(applyRestoredBlocks).toHaveBeenCalledWith(restoredBlocks, expect.any(String));
    // List refetched and grew.
    await waitFor(() => expect(listVersions).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('Restored from First draft')).toBeInTheDocument();
  });

  it('refetch_failure_after_restore_keeps_stale_list_with_inline_retry', async () => {
    // First load succeeds; the post-restore refetch fails. History must NOT be
    // wiped to a blank error panel — the already-shown rows stay, with an inline
    // refresh-error line + retry (M1 review fix).
    listVersions
      .mockResolvedValueOnce([
        version({ number: 2, name: 'Second pass' }),
        version({ number: 1, name: 'First draft' }),
      ])
      .mockRejectedValueOnce(new ManuscriptApiError(500, 'history index offline'));
    restoreVersion.mockResolvedValue(manuscript([block('restored prose')]));

    renderRail();
    const rows = await screen.findAllByTestId('bp-version-row');
    fireEvent.click(rows[1]); // select v1

    const restoreBtn = screen.getByRole('button', { name: /^restore/i });
    await waitFor(() => expect(restoreBtn).not.toBeDisabled());
    fireEvent.click(restoreBtn);

    await waitFor(() => expect(listVersions).toHaveBeenCalledTimes(2));
    // Inline refresh error appears...
    expect(await screen.findByText(/couldn't refresh history/i)).toBeInTheDocument();
    // ...but the stale list is still rendered (not wiped).
    expect(screen.getAllByTestId('bp-version-row')).toHaveLength(2);
    expect(screen.getByText('First draft')).toBeInTheDocument();
    // A retry control is offered.
    expect(screen.getByRole('button', { name: /^retry$/i })).toBeInTheDocument();
  });

  it('diff_failure_falls_back_to_side_by_side', async () => {
    listVersions.mockResolvedValue([
      version({ number: 2, name: 'Second pass' }),
      version({ number: 1, name: 'First draft' }),
    ]);
    diffVersions.mockRejectedValue(new ManuscriptApiError(500, 'diff engine down'));
    getVersion.mockImplementation((_p: string, n: number) =>
      Promise.resolve(
        docVersion({
          number: n,
          name: n === 1 ? 'First draft' : 'Second pass',
          blocks: [block(`full text of v${n}`)],
        }),
      ),
    );

    renderRail();
    const rows = await screen.findAllByTestId('bp-version-row');
    fireEvent.click(rows[0]);
    fireEvent.click(rows[1]);

    // Falls back to fetching both full versions and showing them plainly.
    await waitFor(() => expect(getVersion).toHaveBeenCalledWith('p1', 1, 'manuscript'));
    expect(getVersion).toHaveBeenCalledWith('p1', 2, 'manuscript');
    const fallback = await screen.findByTestId('bp-diff-fallback');
    expect(fallback).toHaveTextContent('full text of v1');
    expect(fallback).toHaveTextContent('full text of v2');
  });

  // ---- GW3.3: doc scoping (concept) -----------------------------------------

  it('concept_scope_threads_doc_into_every_api_call', async () => {
    listVersions.mockResolvedValue([version({ number: 1, name: 'Concept v1' })]);
    restoreVersion.mockResolvedValue(manuscript([block('restored concept')]));
    render(
      <HistoryRail
        projectId="p1"
        doc="concept"
        flushEditor={flushEditor}
        applyRestoredBlocks={applyRestoredBlocks}
        acquireEditorFreeze={acquireEditorFreeze}
        releaseEditorFreeze={releaseEditorFreeze}
      />,
    );
    const row = await screen.findByTestId('bp-version-row');
    await waitFor(() => expect(listVersions).toHaveBeenCalledWith('p1', 'concept'));
    fireEvent.click(row);
    fireEvent.click(screen.getByRole('button', { name: /^restore/i }));
    await waitFor(() => expect(restoreVersion).toHaveBeenCalledWith('p1', 1, 'concept'));
  });

  it('concept_scope_list_error_uses_concept_copy', async () => {
    listVersions.mockRejectedValue(new ManuscriptApiError(500, 'db down'));
    render(
      <HistoryRail
        projectId="p1"
        doc="concept"
        flushEditor={flushEditor}
        applyRestoredBlocks={applyRestoredBlocks}
        acquireEditorFreeze={acquireEditorFreeze}
        releaseEditorFreeze={releaseEditorFreeze}
      />,
    );
    expect(
      await screen.findByText(/this concept's history wouldn't load/i),
    ).toBeInTheDocument();
  });

  it('restoreDisabledReason_renders_disabled_restore_with_reason', async () => {
    listVersions.mockResolvedValue([version({ number: 1 })]);
    render(
      <HistoryRail
        projectId="p1"
        doc="concept"
        restoreDisabledReason="The concept is still loading"
        flushEditor={flushEditor}
        applyRestoredBlocks={applyRestoredBlocks}
        acquireEditorFreeze={acquireEditorFreeze}
        releaseEditorFreeze={releaseEditorFreeze}
      />,
    );
    fireEvent.click(await screen.findByTestId('bp-version-row'));
    const btn = screen.getByRole('button', { name: /^restore/i });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'The concept is still loading');
    expect(restoreVersion).not.toHaveBeenCalled();
  });

  it('onBusyChange_fires_true_then_false_around_restore', async () => {
    listVersions.mockResolvedValue([version({ number: 1 })]);
    restoreVersion.mockResolvedValue(manuscript([block('x')]));
    const onBusyChange = vi.fn();
    render(
      <HistoryRail
        projectId="p1"
        doc="manuscript"
        onBusyChange={onBusyChange}
        flushEditor={flushEditor}
        applyRestoredBlocks={applyRestoredBlocks}
        acquireEditorFreeze={acquireEditorFreeze}
        releaseEditorFreeze={releaseEditorFreeze}
      />,
    );
    fireEvent.click(await screen.findByTestId('bp-version-row'));
    fireEvent.click(screen.getByRole('button', { name: /^restore/i }));
    await waitFor(() => expect(onBusyChange).toHaveBeenCalledWith(false));
    expect(onBusyChange.mock.calls.map((c) => c[0])).toEqual([true, false]);
  });
});

// ---- integration: the never-rewrite restore constraint --------------------

describe('HistoryRail + ManuscriptEditor restore constraint', () => {
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  /** Real editor bridged to the rail exactly as WorkspacePage wires them. */
  function Harness({ debounceMs, onReady }: { debounceMs: number; onReady: (e: Editor) => void }) {
    const ref = useRef<ManuscriptEditorHandle>(null);
    return (
      <>
        <ManuscriptEditor ref={ref} projectId="p1" debounceMs={debounceMs} onEditorReady={onReady} />
        <HistoryRail
          projectId="p1"
          doc="manuscript"
          flushEditor={() => ref.current?.flush() ?? Promise.resolve(true)}
          applyRestoredBlocks={(b) => ref.current?.applyBlocks(b)}
          acquireEditorFreeze={() => ref.current?.setEditable(false)}
          releaseEditorFreeze={() => ref.current?.setEditable(true)}
        />
      </>
    );
  }

  it('restore_cancels_pending_autosave', async () => {
    getManuscript.mockResolvedValue(manuscript([block('opening line')]));
    saveBlocks.mockResolvedValue(manuscript([]));
    listVersions.mockResolvedValue([version({ number: 1, name: 'First draft' })]);
    // Restore returns a DIFFERENT manuscript than what's being typed.
    restoreVersion.mockResolvedValue(manuscript([block('the restored past')]));

    const captured: { editor: Editor | null } = { editor: null };
    render(<Harness debounceMs={800} onReady={(e) => { captured.editor = e; }} />);

    await waitFor(() => {
      expect(captured.editor).toBeTruthy();
      expect(captured.editor!.isEditable).toBe(true);
    });
    const row = await screen.findByTestId('bp-version-row');
    const editor = captured.editor!;

    // Type: now dirty with a debounce timer pending (fake timers, not advanced).
    vi.useFakeTimers();
    act(() => {
      editor.chain().focus().insertContent('unsaved fresh words ').run();
    });
    expect(saveBlocks).not.toHaveBeenCalled();

    // Select v1 and restore.
    fireEvent.click(row);
    const restoreBtn = screen.getByRole('button', { name: /^restore/i });
    fireEvent.click(restoreBtn);

    // Drive the async restore flow (flush PUT -> restore POST -> apply -> refetch).
    await act(async () => {
      for (let i = 0; i < 30; i++) await Promise.resolve();
    });

    // The restore endpoint was hit, preceded by exactly one flush PUT carrying
    // the pre-restore (typed) content — that flush is expected (legs 1+2).
    expect(restoreVersion).toHaveBeenCalledWith('p1', 1, 'manuscript');
    expect(saveBlocks).toHaveBeenCalled();
    expect(savedBlocks(0).some((b) => b.text.includes('unsaved fresh words'))).toBe(true);

    // Now advance well past the debounce: a pending timer, if not cancelled,
    // would fire a STALE PUT of the pre-restore doc here — that is the bug (leg 3).
    const callsAfterRestore = saveBlocks.mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(60_000);
      for (let i = 0; i < 10; i++) await Promise.resolve();
    });
    expect(saveBlocks.mock.calls.length).toBe(callsAfterRestore);
  });

  it('restore_aborts_when_flush_fails', async () => {
    // If the pre-restore flush PUT fails, the writer's unsaved typing exists
    // ONLY in the editor. Proceeding to the POST would overwrite it with the
    // restored version — permanent loss. The restore must abort instead.
    getManuscript.mockResolvedValue(manuscript([block('opening line')]));
    saveBlocks.mockRejectedValue(new ManuscriptApiError(0, 'network down'));
    listVersions.mockResolvedValue([version({ number: 1, name: 'First draft' })]);
    restoreVersion.mockResolvedValue(manuscript([block('the restored past')]));

    const captured: { editor: Editor | null } = { editor: null };
    // A huge debounce: the flush triggered by Restore is the only save path.
    render(<Harness debounceMs={60_000} onReady={(e) => { captured.editor = e; }} />);

    await waitFor(() => {
      expect(captured.editor).toBeTruthy();
      expect(captured.editor!.isEditable).toBe(true);
    });
    const row = await screen.findByTestId('bp-version-row');
    const editor = captured.editor!;

    act(() => {
      editor.chain().focus().insertContent('doomed words ').run();
    });

    fireEvent.click(row);
    fireEvent.click(screen.getByRole('button', { name: /^restore/i }));

    // The flush PUT fails → restore must abort BEFORE the POST.
    await waitFor(() => expect(saveBlocks).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByText(/nothing was restored/i)).toBeInTheDocument(),
    );
    expect(restoreVersion).not.toHaveBeenCalled();

    // The writer's text is untouched, the dirty state (save banner) preserved,
    // and the editor is usable again.
    expect(editor.getText()).toContain('doomed words');
    expect(editor.getText()).toContain('opening line');
    expect(editor.getText()).not.toContain('the restored past');
    expect(screen.getByTestId('bp-save-banner')).toBeInTheDocument();
    expect(editor.isEditable).toBe(true);
  });

  it('typing_during_restore_is_not_silently_lost', async () => {
    // Between flush-resolve and applyBlocks the editor's content is about to
    // be replaced; a keystroke landing there would vanish versionless. The
    // accepted UX: the editor is FROZEN (not editable) for the round-trip,
    // so keystrokes are rejected rather than silently destroyed.
    getManuscript.mockResolvedValue(manuscript([block('opening line')]));
    saveBlocks.mockResolvedValue(manuscript([]));
    listVersions.mockResolvedValue([version({ number: 1, name: 'First draft' })]);
    let resolveRestore!: (m: Manuscript) => void;
    restoreVersion.mockImplementation(
      () => new Promise<Manuscript>((r) => { resolveRestore = r; }),
    );

    const captured: { editor: Editor | null } = { editor: null };
    render(<Harness debounceMs={60_000} onReady={(e) => { captured.editor = e; }} />);

    await waitFor(() => {
      expect(captured.editor).toBeTruthy();
      expect(captured.editor!.isEditable).toBe(true);
    });
    const row = await screen.findByTestId('bp-version-row');
    const editor = captured.editor!;

    fireEvent.click(row);
    fireEvent.click(screen.getByRole('button', { name: /^restore/i }));

    // Restore is in flight (POST pending) → the editor is frozen.
    await waitFor(() => expect(restoreVersion).toHaveBeenCalledWith('p1', 1, 'manuscript'));
    expect(editor.isEditable).toBe(false);

    // POST resolves → restored content applied, editor editable again.
    await act(async () => {
      resolveRestore(manuscript([block('the restored past')]));
      for (let i = 0; i < 15; i++) await Promise.resolve();
    });
    expect(editor.isEditable).toBe(true);
    expect(editor.getText()).toContain('the restored past');
  });

  it('applyBlocks_clears_load_error_state', async () => {
    // Restoring into an editor whose initial GET failed must not leave the
    // load-error panel up over a successfully restored manuscript.
    getManuscript.mockRejectedValue(new ManuscriptApiError(500, 'db down'));
    const ref = createRef<ManuscriptEditorHandle>();
    render(<ManuscriptEditor ref={ref} projectId="p1" />);

    await screen.findByText(/wouldn't load/i);
    await waitFor(() => expect(ref.current).toBeTruthy());

    act(() => {
      ref.current!.applyBlocks([block('restored prose')]);
    });

    expect(screen.queryByText(/wouldn't load/i)).toBeNull();
    await waitFor(() => expect(screen.getByText('restored prose')).toBeInTheDocument());
  });
});
