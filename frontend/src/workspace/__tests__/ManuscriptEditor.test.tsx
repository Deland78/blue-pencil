/**
 * Task 7 — ManuscriptEditor.
 *
 * These run a REAL TipTap editor (per the strict schema in workspace/blocks.ts
 * + ManuscriptEditor's manuscriptExtensions) — only the api module is mocked.
 * They pin: headings render as real nodes (no raw #), autosave debounces to a
 * single PUT, Snapshot hits the endpoint, a save failure surfaces a sticky
 * banner without losing the writer's text, block ids stay stable across saves
 * (new + pasted-duplicate), and pasted rich content normalizes to paragraphs.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, act, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import { ManuscriptEditor, type ManuscriptEditorHandle } from '../ManuscriptEditor';
import { manuscriptExtensions, blocksToTiptapDoc } from '../blocks';
import { ManuscriptApiError } from '../api';
import type { Block } from '../blocks';
import type { Manuscript, DocVersion } from '../api';
import * as api from '../api';

// Mock the HTTP layer only; keep the real error class + everything else.
vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    getManuscript: vi.fn(),
    saveBlocks: vi.fn(),
    createSnapshot: vi.fn(),
    snapshotBeforeReplaceAll: vi.fn(),
  };
});

const getManuscript = vi.mocked(api.getManuscript);
const saveBlocks = vi.mocked(api.saveBlocks);
const createSnapshot = vi.mocked(api.createSnapshot);
const snapshotBeforeReplaceAll = vi.mocked(api.snapshotBeforeReplaceAll);

/**
 * Minimal structural shape of TipTap's getJSON() output for the provenance
 * assertions below. TipTap 3 types doc content as a NodeType/TextType union
 * whose node member has no `.text`; these tests inspect plain JSON, so a
 * simple recursive record is the honest type.
 */
type JsonNode = {
  type?: string;
  text?: string;
  attrs?: Record<string, unknown>;
  content?: JsonNode[];
};

/** Doc's top-level nodes from a live editor, as plain JSON. */
function docContent(editor: Editor): JsonNode[] {
  return (editor.getJSON() as JsonNode).content ?? [];
}

function manuscript(blocks: Block[]): Manuscript {
  return {
    id: 'm1',
    project_id: 'p1',
    kind: 'manuscript',
    blocks,
    version_count: 0,
    word_count: 0,
    updated_at: new Date().toISOString(),
  };
}

function docVersion(over: Partial<DocVersion> = {}): DocVersion {
  return {
    id: 'v1',
    document_id: 'm1',
    project_id: 'p1',
    number: 1,
    name: 'Snapshot 1',
    kind: 'manual',
    word_count: 0,
    created_at: new Date().toISOString(),
    blocks: [],
    ...over,
  };
}

/** Render the editor and capture its live TipTap instance for driving edits. */
function setup(blocks: Block[], props: { debounceMs?: number } = {}) {
  const ref: { editor: Editor | null } = { editor: null };
  getManuscript.mockResolvedValue(manuscript(blocks));
  const utils = render(
    <ManuscriptEditor
      projectId="p1"
      debounceMs={props.debounceMs ?? 800}
      onEditorReady={(e) => {
        ref.editor = e;
      }}
    />,
  );
  return { ...utils, getEditor: () => ref.editor };
}

/** Wait until the manuscript has loaded and the editor is editable. */
async function ready(getEditor: () => Editor | null) {
  await waitFor(() => {
    const e = getEditor();
    expect(e).toBeTruthy();
    expect(e!.isEditable).toBe(true);
  });
  return getEditor()!;
}

/** The blocks argument of the Nth (0-based) saveBlocks call. */
function savedBlocks(n: number): Block[] {
  return saveBlocks.mock.calls[n][1] as Block[];
}

beforeEach(() => {
  saveBlocks.mockResolvedValue(manuscript([]));
  createSnapshot.mockResolvedValue(docVersion());
  snapshotBeforeReplaceAll.mockResolvedValue(docVersion());
});

afterEach(() => {
  // Unmount FIRST: the editor's unmount flush fires a PUT for any dirty doc,
  // and that call must land before we wipe mock state — otherwise it leaks
  // into the next test's call history (the global cleanup runs after this).
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('ManuscriptEditor', () => {
  it('renders_blocks_including_headings_without_raw_hash', async () => {
    const { container, getEditor } = setup([
      { id: 'aaaaaaaaaaaa', type: 'heading', origin: 'writer', text: 'Chapter One', level: 1 },
      { id: 'bbbbbbbbbbbb', type: 'paragraph', origin: 'writer', text: 'It was a dark and stormy night.' },
      { id: 'cccccccccccc', type: 'heading', origin: 'ai_draft', text: 'Epilogue', level: 2 },
    ]);
    await ready(getEditor);

    // Headings are real DOM heading nodes, not literal markdown text.
    await waitFor(() => expect(container.querySelector('h1')).toBeInTheDocument());
    expect(container.querySelector('h1')).toHaveTextContent('Chapter One');
    expect(container.querySelector('h2')).toHaveTextContent('Epilogue');
    expect(screen.getByText('It was a dark and stormy night.')).toBeInTheDocument();
    // No raw '#' leaked into the rendered prose.
    expect(container.querySelector('.ProseMirror')!.textContent).not.toContain('#');
  });

  it('autosave_fires_once_after_debounce', async () => {
    const { getEditor } = setup([], { debounceMs: 800 });
    const editor = await ready(getEditor);

    // Switch to fake timers now that the async load is done, to drive the
    // debounce boundary precisely.
    vi.useFakeTimers();
    act(() => {
      editor.chain().focus().insertContent('Hello world').run();
    });

    // Just shy of the debounce window: nothing saved yet.
    act(() => {
      vi.advanceTimersByTime(799);
    });
    expect(saveBlocks).not.toHaveBeenCalled();

    // Cross the boundary → exactly one save.
    act(() => {
      vi.advanceTimersByTime(2);
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(saveBlocks).toHaveBeenCalledTimes(1);
    // Token threading (J8 fix 1b): every autosave carries the last-read
    // updated_at as the staleness token.
    expect(saveBlocks).toHaveBeenCalledWith('p1', expect.any(Array), expect.any(String));
  });

  it('snapshot_button_calls_endpoint', async () => {
    const { getEditor } = setup([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'Some prose.' },
    ]);
    await ready(getEditor);

    const btn = screen.getByRole('button', { name: /snapshot/i });
    await waitFor(() => expect(btn).not.toBeDisabled());
    fireEvent.click(btn);

    await waitFor(() => expect(createSnapshot).toHaveBeenCalledWith('p1'));
    // The toast confirms the snapshot in-workspace.
    expect(await screen.findByTestId('bp-toast')).toBeInTheDocument();
  });

  it('save_failure_shows_banner_and_preserves_text', async () => {
    // First save fails at the network level (status 0), later saves succeed.
    saveBlocks
      .mockRejectedValueOnce(new ManuscriptApiError(0, 'network down'))
      .mockResolvedValue(manuscript([]));

    const { container, getEditor } = setup([], { debounceMs: 20 });
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('Precious unsaved words').run();
    });

    // Sticky banner appears with a Retry affordance...
    const banner = await screen.findByTestId('bp-save-banner');
    expect(banner).toBeInTheDocument();
    // ...carrying the FDD's exact local-draft guarantee (fdd.md:56)...
    expect(banner).toHaveTextContent(/your text is kept locally until saved/i);
    // ...and the writer's text is still on the page (local-draft guarantee).
    expect(container.querySelector('.ProseMirror')!.textContent).toContain('Precious unsaved words');

    // Retry re-PUTs the CURRENT editor state and clears the banner.
    fireEvent.click(screen.getByRole('button', { name: /retry/i }));
    await waitFor(() => expect(screen.queryByTestId('bp-save-banner')).toBeNull());

    const lastCall = saveBlocks.mock.calls.at(-1)![1] as Block[];
    expect(lastCall.some((b) => b.text.includes('Precious unsaved words'))).toBe(true);
  });

  it('new_block_id_stable_across_two_autosaves', async () => {
    const { getEditor } = setup([], { debounceMs: 20 });
    const editor = await ready(getEditor);

    // Type a brand-new paragraph (no pre-existing blockId).
    act(() => {
      editor.chain().focus().insertContent('A fresh line').run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(1));
    const firstId = savedBlocks(0).find((b) => b.text.includes('A fresh line'))!.id;
    expect(firstId).toMatch(/^[0-9a-f]{12}$/);

    // Edit the same (unchanged-identity) paragraph again.
    act(() => {
      editor.chain().focus('end').insertContent(' extended').run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(2));
    const secondId = savedBlocks(1).find((b) => b.text.includes('A fresh line'))!.id;

    // Same id across both autosaves — the stamp wrote it back into the doc.
    expect(secondId).toBe(firstId);
  });

  it('pasted_duplicate_gets_one_new_stable_id', async () => {
    const { getEditor } = setup(
      [{ id: 'deadbeef0001', type: 'paragraph', origin: 'writer', text: 'original paragraph' }],
      { debounceMs: 20 },
    );
    const editor = await ready(getEditor);

    // Simulate a paste at the end of the doc: a paragraph carrying the SAME
    // blockId as its source (ProseMirror copy/paste preserves node attrs).
    act(() => {
      editor
        .chain()
        .focus('end')
        .insertContent({
          type: 'paragraph',
          attrs: { origin: 'writer', blockId: 'deadbeef0001' },
          content: [{ type: 'text', text: 'pasted copy' }],
        })
        .run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(1));

    const blocks1 = savedBlocks(0);
    expect(blocks1).toHaveLength(2);
    const original = blocks1.find((b) => b.text.includes('original'))!;
    const copy = blocks1.find((b) => b.text.includes('pasted copy'))!;
    // First occurrence keeps its id; the pasted duplicate gets exactly one new one.
    expect(original.id).toBe('deadbeef0001');
    expect(copy.id).not.toBe('deadbeef0001');
    expect(copy.id).toMatch(/^[0-9a-f]{12}$/);
    const copyId = copy.id;

    // Edit again — the freshly minted id for the copy must now stay put.
    act(() => {
      editor.chain().focus('end').insertContent('!').run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(2));
    const copyAgain = savedBlocks(1).find((b) => b.text.includes('pasted copy'))!;
    expect(copyAgain.id).toBe(copyId);
  });

  it('sustained_typing_saves_via_max_wait', async () => {
    // A writer in flow types with sub-debounce pauses. A pure trailing
    // debounce would NEVER save; the max-wait forces a PUT once dirtiness has
    // persisted MAX_WAIT_MS (5s) regardless of keystroke resets.
    const { getEditor } = setup([], { debounceMs: 800 });
    const editor = await ready(getEditor);

    vi.useFakeTimers(); // fakes Date too, so the max-wait clock advances
    // 4 keystrokes 500ms apart (t=0..2000): every gap < 800ms, no save yet.
    for (let i = 0; i < 4; i++) {
      act(() => {
        editor.chain().focus('end').insertContent('x').run();
      });
      await act(async () => {
        vi.advanceTimersByTime(500);
      });
    }
    expect(saveBlocks).not.toHaveBeenCalled();

    // Keep typing at the same cadence through t=6000: the max-wait boundary
    // (5s of continuous dirtiness) forces a save even though the trailing
    // debounce keeps being reset.
    for (let i = 0; i < 8; i++) {
      act(() => {
        editor.chain().focus('end').insertContent('x').run();
      });
      await act(async () => {
        vi.advanceTimersByTime(500);
      });
    }
    expect(saveBlocks).toHaveBeenCalled();
    vi.useRealTimers();
  });

  it('unmount_flushes_pending_save', async () => {
    // Type, then leave before the debounce fires: the unmount cleanup must
    // serialize the in-memory doc and fire the PUT — never silently drop it.
    const { getEditor, unmount } = setup([], { debounceMs: 60_000 });
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('Words typed then abandoned').run();
    });
    expect(saveBlocks).not.toHaveBeenCalled();

    unmount();

    expect(saveBlocks).toHaveBeenCalledTimes(1);
    expect(savedBlocks(0).some((b) => b.text.includes('Words typed then abandoned'))).toBe(true);
  });

  it('unmount_flush_sequences_behind_inflight_save', async () => {
    // If the unmount flush fired concurrently with an in-flight PUT, the
    // server could apply the older payload last and stale content would win
    // permanently. The flush must wait for the in-flight save to settle.
    let resolveFirst!: (v: Manuscript) => void;
    saveBlocks.mockImplementationOnce(
      () => new Promise<Manuscript>((r) => { resolveFirst = r; }),
    );
    const { getEditor, unmount } = setup([], { debounceMs: 20 });
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('first wave').run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(1)); // PUT-1 in flight

    act(() => {
      editor.chain().focus('end').insertContent(' second wave').run();
    });
    unmount();

    // While PUT-1 is unsettled, the flush PUT must not have fired.
    await act(async () => {
      for (let i = 0; i < 5; i++) await Promise.resolve();
    });
    expect(saveBlocks).toHaveBeenCalledTimes(1);

    // PUT-1 settles → the flush fires, carrying the NEWER payload.
    await act(async () => {
      resolveFirst(manuscript([]));
      for (let i = 0; i < 8; i++) await Promise.resolve();
    });
    expect(saveBlocks).toHaveBeenCalledTimes(2);
    const last = saveBlocks.mock.calls.at(-1)![1] as Block[];
    expect(last.some((b) => b.text.includes('first wave second wave'))).toBe(true);
  });

  it('indicator_stays_dirty_when_edit_lands_during_inflight_save', async () => {
    // An edit that arrives while a PUT is in flight was NOT in that PUT's
    // payload — when the PUT resolves, the indicator must not claim "Saved".
    let resolveFirst!: (v: Manuscript) => void;
    saveBlocks.mockImplementationOnce(
      () => new Promise<Manuscript>((r) => { resolveFirst = r; }),
    );
    const ref: { editor: Editor | null } = { editor: null };
    getManuscript.mockResolvedValue(manuscript([]));
    const view = render(
      <ManuscriptEditor projectId="p1" debounceMs={20} onEditorReady={(e) => { ref.editor = e; }} />,
    );
    const editor = await ready(() => ref.editor);

    act(() => {
      editor.chain().focus().insertContent('first').run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(1)); // in flight

    // Slow the debounce so the follow-up edit's own timer can't fire here.
    view.rerender(
      <ManuscriptEditor projectId="p1" debounceMs={60_000} onEditorReady={(e) => { ref.editor = e; }} />,
    );
    act(() => {
      editor.chain().focus('end').insertContent(' second').run();
    });

    // First PUT (without " second") resolves…
    await act(async () => {
      resolveFirst(manuscript([]));
      for (let i = 0; i < 5; i++) await Promise.resolve();
    });

    // …and the indicator stays honest: unsaved text exists.
    expect(screen.getByTestId('bp-save-state')).toHaveTextContent('Unsaved changes');
    expect(screen.getByTestId('bp-save-state')).not.toHaveTextContent(/^Saved$/);
  });

  it('snapshot_flushes_dirty_state_first', async () => {
    // Snapshot versions the SERVER's blocks — snapshotting while dirty must
    // flush the editor state first or the version silently omits new text.
    const { getEditor } = setup([], { debounceMs: 60_000 });
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('fresh words').run();
    });
    fireEvent.click(screen.getByRole('button', { name: /snapshot/i }));

    await waitFor(() => expect(createSnapshot).toHaveBeenCalledWith('p1'));
    expect(saveBlocks).toHaveBeenCalledTimes(1);
    expect(savedBlocks(0).some((b) => b.text.includes('fresh words'))).toBe(true);
    // The PUT strictly precedes the POST.
    expect(saveBlocks.mock.invocationCallOrder[0]).toBeLessThan(
      createSnapshot.mock.invocationCallOrder[0],
    );
  });

  it('retry_reputs_text_typed_after_failure', async () => {
    // Text typed AFTER a failed save must ride along on Retry.
    saveBlocks
      .mockRejectedValueOnce(new ManuscriptApiError(0, 'network down'))
      .mockRejectedValueOnce(new ManuscriptApiError(0, 'still down'))
      .mockResolvedValue(manuscript([]));

    const { getEditor } = setup([], { debounceMs: 20 });
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('Precious words').run();
    });
    await screen.findByTestId('bp-save-banner');

    act(() => {
      editor.chain().focus('end').insertContent(' and even more').run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(2)); // auto-save also failed

    fireEvent.click(screen.getByRole('button', { name: /retry/i }));
    await waitFor(() => expect(screen.queryByTestId('bp-save-banner')).toBeNull());

    const last = saveBlocks.mock.calls.at(-1)![1] as Block[];
    expect(last.some((b) => b.text.includes('Precious words and even more'))).toBe(true);
  });

  it('paste_above_reminted_copy_not_original', () => {
    // Provenance, not doc order: pasting a copy ABOVE the original must
    // re-mint the COPY. If the original were re-minted instead, undoing the
    // paste (which isn't undoable for addToHistory:false stamps) would
    // permanently strip the original's id and orphan Phase-2 anchors.
    const editor = new Editor({
      extensions: manuscriptExtensions(),
      content: blocksToTiptapDoc([
        { id: 'deadbeef0001', type: 'paragraph', origin: 'writer', text: 'original paragraph' },
      ]),
    });
    editor.commands.insertContentAt(0, {
      type: 'paragraph',
      attrs: { origin: 'writer', blockId: 'deadbeef0001' },
      content: [{ type: 'text', text: 'pasted above' }],
    });

    const content = docContent(editor);
    expect(content).toHaveLength(2);
    const [pasted, original] = content;
    expect(pasted.content?.[0].text).toBe('pasted above');
    expect(original.content?.[0].text).toBe('original paragraph');
    // The original keeps its id; the pasted copy gets exactly one fresh id.
    expect(original.attrs?.blockId).toBe('deadbeef0001');
    expect(pasted.attrs?.blockId).toMatch(/^[0-9a-f]{12}$/);
    expect(pasted.attrs?.blockId).not.toBe('deadbeef0001');
    editor.destroy();
  });

  it('paste_above_then_undo_leaves_original_id_intact', () => {
    // Paste above + undo must be a true no-op for the original's identity.
    const editor = new Editor({
      extensions: manuscriptExtensions(),
      content: blocksToTiptapDoc([
        { id: 'deadbeef0001', type: 'paragraph', origin: 'writer', text: 'original paragraph' },
      ]),
    });
    editor.commands.insertContentAt(0, {
      type: 'paragraph',
      attrs: { origin: 'writer', blockId: 'deadbeef0001' },
      content: [{ type: 'text', text: 'pasted above' }],
    });
    editor.commands.undo();

    const content = docContent(editor);
    expect(content).toHaveLength(1);
    expect(content[0].content?.[0].text).toBe('original paragraph');
    expect(content[0].attrs?.blockId).toBe('deadbeef0001');
    editor.destroy();
  });

  it('enter_at_paragraph_start_keeps_id_with_the_text', () => {
    // Splitting at the very start of a paragraph must keep the id on the node
    // that holds the TEXT (anchors bind to text), not exile it to a fresh id.
    const editor = new Editor({
      extensions: manuscriptExtensions(),
      content: blocksToTiptapDoc([
        { id: 'deadbeef0001', type: 'paragraph', origin: 'writer', text: 'original paragraph' },
      ]),
    });
    editor.commands.setTextSelection(1);
    editor.commands.splitBlock();

    const content = docContent(editor);
    expect(content).toHaveLength(2);
    const withText = content.find((n) => n.content?.[0]?.text === 'original paragraph')!;
    const empty = content.find((n) => !n.content)!;
    expect(withText).toBeTruthy();
    expect(empty).toBeTruthy();
    expect(withText.attrs?.blockId).toBe('deadbeef0001');
    expect(empty.attrs?.blockId).not.toBe('deadbeef0001');
    editor.destroy();
  });

  it('save_response_origin_change_updates_node_attrs_without_text_or_cursor_disruption', async () => {
    // The server claims the edited AI block as the writer's; the save response
    // echoes the PUT blocks but flips their origin to writer.
    saveBlocks.mockImplementation(async (_pid, blocks) =>
      manuscript(blocks.map((b) => ({ ...b, origin: 'writer' as Block['origin'] }))),
    );
    const { container, getEditor } = setup(
      [{ id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'ai_draft', text: 'AI wrote this' }],
      { debounceMs: 20 },
    );
    const editor = await ready(getEditor);
    // Starts tinted as AI.
    expect(container.querySelector('[data-origin="ai_draft"]')).toBeInTheDocument();

    act(() => {
      editor.chain().focus('end').insertContent(' — mine now').run();
    });
    const selBefore = editor.state.selection.from;

    await waitFor(() => expect(saveBlocks).toHaveBeenCalled());
    // Reconcile re-attributes the node to the writer...
    await waitFor(() =>
      expect(container.querySelector('[data-origin="writer"]')).toBeInTheDocument(),
    );
    expect(container.querySelector('[data-origin="ai_draft"]')).toBeNull();
    // ...text is untouched, and the cursor did not jump.
    expect(container.querySelector('.ProseMirror')!.textContent).toContain('AI wrote this — mine now');
    expect(editor.state.selection.from).toBe(selBefore);
  });

  it('reconciliation_never_alters_structure', async () => {
    // A save response describing a WHOLLY different manuscript (other ids, other
    // count) must not touch the editor's structure — reconcile only re-tints
    // nodes whose id appears in the response.
    saveBlocks.mockImplementation(async () =>
      manuscript([
        { id: 'foreignid001', type: 'paragraph', origin: 'writer', text: 'totally different' },
        { id: 'foreignid002', type: 'heading', origin: 'ai_edit', text: 'and another', level: 2 },
        { id: 'foreignid003', type: 'paragraph', origin: 'ai_draft', text: 'third' },
      ]),
    );
    const { getEditor } = setup(
      [
        { id: 'blockone0001', type: 'paragraph', origin: 'writer', text: 'First block' },
        { id: 'blocktwo0002', type: 'paragraph', origin: 'writer', text: 'Second block' },
      ],
      { debounceMs: 20 },
    );
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus('end').insertContent('!').run();
    });
    await waitFor(() => expect(saveBlocks).toHaveBeenCalled());
    await act(async () => {
      for (let i = 0; i < 5; i++) await Promise.resolve();
    });

    const content = docContent(editor);
    expect(content).toHaveLength(2);
    expect(content[0].content?.[0].text).toBe('First block');
    expect(content[1].content?.[0].text).toContain('Second block');
    // No id matched, so no origin was rewritten.
    expect(content.every((n) => n.attrs?.origin === 'writer')).toBe(true);
  });

  it('reconciliation_does_not_schedule_autosave', async () => {
    saveBlocks.mockImplementation(async (_pid, blocks) =>
      manuscript(blocks.map((b) => ({ ...b, origin: 'writer' as Block['origin'] }))),
    );
    const { getEditor } = setup(
      [{ id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'ai_draft', text: 'AI text' }],
      { debounceMs: 800 },
    );
    const editor = await ready(getEditor);

    vi.useFakeTimers();
    act(() => {
      editor.chain().focus('end').insertContent(' edited').run();
    });
    // Cross the debounce → exactly one save, whose response drives a reconcile.
    await act(async () => {
      vi.advanceTimersByTime(801);
      for (let i = 0; i < 6; i++) await Promise.resolve();
    });
    expect(saveBlocks).toHaveBeenCalledTimes(1);
    // The reconcile actually ran (node re-attributed)...
    expect(editor.state.doc.firstChild?.attrs.origin).toBe('writer');

    // ...but it did NOT schedule another autosave: nothing more fires.
    await act(async () => {
      vi.advanceTimersByTime(6000);
      for (let i = 0; i < 6; i++) await Promise.resolve();
    });
    expect(saveBlocks).toHaveBeenCalledTimes(1);
  });

  // ---- staleness token (Phase 4 J8 review fix 1b) --------------------------
  // Every autosave/flush threads the manuscript's last-read `updated_at`; a 409
  // (an expand job $push-ed ai_draft blocks mid-flight) refetches, REBASES the
  // writer's edits over the fresh server doc (AI sections survive, writer text
  // sacred), and retries exactly once.

  it('autosave_409_rebases_keeps_appended_ai_blocks_and_retries_once', async () => {
    const writerBlock: Block = {
      id: 'w1aaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'The cat sat.',
    };
    const aiBlock: Block = {
      id: 'ai1bbbbbbbbb', type: 'paragraph', origin: 'ai_draft', text: 'AI paragraph landed.',
    };
    // Load: token TOK0.
    getManuscript.mockResolvedValueOnce({ ...manuscript([writerBlock]), updated_at: 'TOK0' });
    // 409 refetch: the server gained the expand's AI block, token TOK1.
    getManuscript.mockResolvedValueOnce({
      ...manuscript([writerBlock, aiBlock]),
      updated_at: 'TOK1',
    });
    saveBlocks
      .mockRejectedValueOnce(new ManuscriptApiError(409, 'manuscript changed under you — reload before saving.'))
      .mockImplementationOnce(async (_pid, blocks) => ({
        ...manuscript(blocks as Block[]),
        updated_at: 'TOK2',
      }));

    const ref: { editor: Editor | null } = { editor: null };
    render(
      <ManuscriptEditor
        projectId="p1"
        debounceMs={20}
        onEditorReady={(e) => { ref.editor = e; }}
      />,
    );
    const editor = await ready(() => ref.editor);

    act(() => {
      editor.chain().focus('end').insertContent(' Then it left.').run();
    });

    await waitFor(() => expect(saveBlocks).toHaveBeenCalledTimes(2));
    // First save carried the token read at load; the retry carried the
    // refetched token.
    expect(saveBlocks.mock.calls[0][2]).toBe('TOK0');
    expect(saveBlocks.mock.calls[1][2]).toBe('TOK1');
    // The retry's rebased payload keeps BOTH the appended AI block and the
    // writer's edit — the deletion scenario this guards against.
    const retried = savedBlocks(1);
    expect(retried.some((b) => b.id === aiBlock.id)).toBe(true);
    expect(retried.find((b) => b.id === writerBlock.id)?.text).toContain('Then it left.');
    // The editor doc adopted the surviving AI section.
    await waitFor(() => expect(editor.getText()).toContain('AI paragraph landed.'));
    // Settled clean — one retry, no banner.
    await waitFor(() =>
      expect(screen.getByTestId('bp-save-state')).toHaveTextContent('Saved'),
    );
    expect(screen.queryByTestId('bp-save-banner')).toBeNull();
    expect(saveBlocks).toHaveBeenCalledTimes(2);
  });

  it('flush_during_dirty_expand_landing_keeps_ai_blocks', async () => {
    // The StoryRail expand-landing choreography flushes a DIRTY editor whose
    // serialized doc lacks the just-pushed AI blocks. With the token threaded,
    // that flush 409s and rebases instead of deleting them.
    const writerBlock: Block = {
      id: 'w1aaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'Opening line.',
    };
    const aiBlock: Block = {
      id: 'ai2ccccccccc', type: 'paragraph', origin: 'ai_draft', text: 'Expanded beat prose.',
    };
    getManuscript.mockResolvedValueOnce({ ...manuscript([writerBlock]), updated_at: 'TOK0' });
    getManuscript.mockResolvedValueOnce({
      ...manuscript([writerBlock, aiBlock]),
      updated_at: 'TOK1',
    });
    saveBlocks
      .mockRejectedValueOnce(new ManuscriptApiError(409, 'manuscript changed under you — reload before saving.'))
      .mockImplementationOnce(async (_pid, blocks) => ({
        ...manuscript(blocks as Block[]),
        updated_at: 'TOK2',
      }));

    const handleRef = { current: null as null | { flush(): Promise<boolean> } };
    const ref: { editor: Editor | null } = { editor: null };
    render(
      <ManuscriptEditor
        ref={handleRef as never}
        projectId="p1"
        debounceMs={60_000} // debounce never fires — flush drives the save
        onEditorReady={(e) => { ref.editor = e; }}
      />,
    );
    const editor = await ready(() => ref.editor);

    act(() => {
      editor.chain().focus('end').insertContent(' A fresh clause.').run();
    });

    let flushed = false;
    await act(async () => {
      flushed = await handleRef.current!.flush();
    });

    expect(flushed).toBe(true);
    expect(saveBlocks).toHaveBeenCalledTimes(2);
    const retried = savedBlocks(1);
    expect(retried.some((b) => b.id === aiBlock.id)).toBe(true);
    expect(retried.find((b) => b.id === writerBlock.id)?.text).toContain('A fresh clause.');
    await waitFor(() => expect(editor.getText()).toContain('Expanded beat prose.'));
  });

  it('second_409_on_retry_surfaces_honest_banner', async () => {
    const writerBlock: Block = {
      id: 'w1aaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'Line one.',
    };
    getManuscript.mockResolvedValueOnce({ ...manuscript([writerBlock]), updated_at: 'TOK0' });
    getManuscript.mockResolvedValueOnce({ ...manuscript([writerBlock]), updated_at: 'TOK1' });
    saveBlocks
      .mockRejectedValueOnce(new ManuscriptApiError(409, 'manuscript changed under you — reload before saving.'))
      .mockRejectedValueOnce(new ManuscriptApiError(409, 'manuscript changed under you — reload before saving.'));

    const ref: { editor: Editor | null } = { editor: null };
    render(
      <ManuscriptEditor
        projectId="p1"
        debounceMs={20}
        onEditorReady={(e) => { ref.editor = e; }}
      />,
    );
    const editor = await ready(() => ref.editor);

    act(() => {
      editor.chain().focus('end').insertContent(' edit').run();
    });

    // Retry ONCE, then stop with an honest notice — never a silent loop.
    await waitFor(() => expect(screen.getByTestId('bp-save-banner')).toBeInTheDocument());
    expect(screen.getByTestId('bp-save-banner')).toHaveTextContent(/changed under you/i);
    expect(saveBlocks).toHaveBeenCalledTimes(2);
  });

  it('pasted_rich_content_normalizes_to_paragraphs', () => {
    // Build the editor with the EXACT schema the component runs on.
    const editor = new Editor({ extensions: manuscriptExtensions(), content: '' });
    editor.commands.setContent(
      '<blockquote><p>a quoted line</p></blockquote>' +
        '<ul><li>item one</li><li>item two</li></ul>' +
        '<hr>' +
        '<h2>A heading</h2>',
      { emitUpdate: false },
    );

    const json = editor.getJSON();
    const types = (json.content ?? []).map((n) => n.type);
    // With blockquote/list/rule absent from the schema, everything collapses to
    // paragraph/heading — no node type is silently dropped.
    expect(types.length).toBeGreaterThan(0);
    expect(types.every((t) => t === 'paragraph' || t === 'heading')).toBe(true);
    // Text content survived the normalization.
    const text = editor.getText();
    expect(text).toContain('a quoted line');
    expect(text).toContain('item one');
    expect(text).toContain('item two');
    editor.destroy();
  });

  // ---- live word count (GW3 P1 Group H) -----------------------------------
  it('word_count_does_not_emit_before_load_then_emits_the_real_count', async () => {
    // Hold the manuscript fetch open so we can prove no "0 words" flash fires
    // while the editor is still loading.
    let resolveMs!: (m: Manuscript) => void;
    getManuscript.mockReturnValue(new Promise<Manuscript>((r) => { resolveMs = r; }));
    const onWordCountChange = vi.fn();

    render(
      <ManuscriptEditor projectId="p1" onWordCountChange={onWordCountChange} />,
    );
    // Before the manuscript lands, the meter is never seeded (no 0-words flash).
    await Promise.resolve();
    expect(onWordCountChange).not.toHaveBeenCalled();

    // Resolve the load with real prose ("Hello world here" = 3, "Foo bar" = 2).
    await act(async () => {
      resolveMs(
        manuscript([
          { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'Hello world here' },
          { id: 'bbbbbbbbbbbb', type: 'paragraph', origin: 'writer', text: 'Foo bar' },
        ]),
      );
      await Promise.resolve();
    });
    await waitFor(() => expect(onWordCountChange).toHaveBeenCalled());
    // The first real emit is the true count — never a 0.
    expect(onWordCountChange.mock.calls[0][0]).toBe(5);
    expect(onWordCountChange).not.toHaveBeenCalledWith(0);
  });
});

// ---------------------------------------------------------------------------
// GW3 Phase 4 — find & replace via the imperative search handle.
// ---------------------------------------------------------------------------

const FIND_OPTS = { caseSensitive: false, wholeWord: false };

function setupRef(blocks: Block[]) {
  const ref: { current: ManuscriptEditorHandle | null } = { current: null };
  getManuscript.mockResolvedValue(manuscript(blocks));
  const utils = render(<ManuscriptEditor ref={ref} projectId="p1" debounceMs={800} />);
  return { ...utils, ref };
}

/** Wait until the manuscript has loaded (its prose is on the page). */
async function readyRef(ref: { current: ManuscriptEditorHandle | null }, text: string) {
  await waitFor(() => expect(ref.current).toBeTruthy());
  await screen.findByText(text);
  return ref.current!;
}

describe('ManuscriptEditor — find & replace', () => {
  it('setQuery counts matches and decorates them', async () => {
    const { ref, container } = setupRef([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'the cat sat by the cat' },
    ]);
    const handle = await readyRef(ref, 'the cat sat by the cat');
    let count = { current: 0, total: 0, capped: false };
    act(() => {
      count = handle.search.setQuery('cat', FIND_OPTS);
    });
    expect(count).toEqual({ current: 1, total: 2, capped: false });
    expect(container.querySelectorAll('.bp-search-match')).toHaveLength(2);
    expect(container.querySelectorAll('.bp-search-current')).toHaveLength(1);

    let next = count;
    act(() => {
      next = handle.search.next();
    });
    expect(next.current).toBe(2);
  });

  it('next() scrolls the active match into view (UAT #6 — follow the match down a long doc)', async () => {
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {});
    try {
      const { ref } = setupRef([
        { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'the cat sat by the cat' },
      ]);
      const handle = await readyRef(ref, 'the cat sat by the cat');
      act(() => { handle.search.setQuery('cat', FIND_OPTS); });
      scrollSpy.mockClear();               // setQuery must not scroll; count only the nav step
      act(() => { handle.search.next(); });
      expect(scrollSpy).toHaveBeenCalled();
      // the node scrolled is the active match (decorated bp-search-current)
      const scrolled = scrollSpy.mock.instances.some(
        (el) => el instanceof Element && el.classList.contains('bp-search-current'),
      );
      expect(scrolled).toBe(true);
    } finally {
      scrollSpy.mockRestore();
    }
  });

  it('replaceCurrent replaces only the active match and advances', async () => {
    const { ref, container } = setupRef([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'cat cat cat' },
    ]);
    const handle = await readyRef(ref, 'cat cat cat');
    act(() => {
      handle.search.setQuery('cat', FIND_OPTS);
    });
    let count = { current: 0, total: 0, capped: false };
    act(() => {
      count = handle.search.replaceCurrent('dog');
    });
    // Only the first match changed → "dog cat cat"; two matches remain.
    // (Decorations fragment the prose into spans, so read the whole textContent.)
    expect(container.querySelector('.ProseMirror')!.textContent).toBe('dog cat cat');
    expect(count.total).toBe(2);
  });

  it('replaceAll snapshots BEFORE mutating, in one undo step', async () => {
    const { ref, container } = setupRef([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'cat cat cat' },
    ]);
    const handle = await readyRef(ref, 'cat cat cat');
    act(() => {
      handle.search.setQuery('cat', FIND_OPTS);
    });
    let outcome: Awaited<ReturnType<typeof handle.search.replaceAll>> | null = null;
    await act(async () => {
      outcome = await handle.search.replaceAll('dog');
    });
    expect(snapshotBeforeReplaceAll).toHaveBeenCalledWith('p1');
    expect(outcome).toEqual({ ok: true, replaced: 3 });
    // Every match replaced.
    expect(container.querySelector('.ProseMirror')!.textContent).toBe('dog dog dog');
    // Snapshot fired BEFORE the persisting save (order proves snapshot-first).
    const snapOrder = snapshotBeforeReplaceAll.mock.invocationCallOrder[0];
    const saveOrder = saveBlocks.mock.invocationCallOrder[0];
    expect(snapOrder).toBeLessThan(saveOrder);
  });

  it('replaceAll ABORTS and mutates nothing when the snapshot fails', async () => {
    snapshotBeforeReplaceAll.mockRejectedValueOnce(new ManuscriptApiError(0, 'network down'));
    const { ref, container } = setupRef([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'cat cat cat' },
    ]);
    const handle = await readyRef(ref, 'cat cat cat');
    act(() => {
      handle.search.setQuery('cat', FIND_OPTS);
    });
    let outcome: Awaited<ReturnType<typeof handle.search.replaceAll>> | null = null;
    await act(async () => {
      outcome = await handle.search.replaceAll('dog');
    });
    expect(outcome).toMatchObject({ ok: false });
    // The manuscript is untouched — the snapshot gate held.
    expect(container.querySelector('.ProseMirror')!.textContent).toBe('cat cat cat');
  });

  it('G1: replaceCurrent advances — "cat cat" → "cats cats", never "catss"', async () => {
    const { ref, container } = setupRef([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'cat cat' },
    ]);
    const handle = await readyRef(ref, 'cat cat');
    act(() => {
      handle.search.setQuery('cat', FIND_OPTS);
    });
    act(() => {
      handle.search.replaceCurrent('cats'); // active moves to the 2nd cat
    });
    expect(container.querySelector('.ProseMirror')!.textContent).toBe('cats cat');
    act(() => {
      handle.search.replaceCurrent('cats');
    });
    // The non-advance bug would re-land on "cat" inside "cats" → "catss cat".
    expect(container.querySelector('.ProseMirror')!.textContent).toBe('cats cats');
  });

  it('I1: replaceAll ABORTS (no snapshot, no replace) when the pre-flush save fails', async () => {
    const ref: { current: ManuscriptEditorHandle | null } = { current: null };
    const ed: { current: Editor | null } = { current: null };
    getManuscript.mockResolvedValue(manuscript([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'cat cat' },
    ]));
    const { container } = render(
      <ManuscriptEditor
        ref={ref}
        projectId="p1"
        debounceMs={800}
        onEditorReady={(e) => {
          ed.current = e;
        }}
      />,
    );
    const handle = await readyRef(ref, 'cat cat');
    await waitFor(() => expect(ed.current).toBeTruthy());
    // A real writer edit dirties the editor; then the save fails.
    act(() => {
      ed.current!.view.dispatch(ed.current!.state.tr.insertText('x', 1));
    });
    saveBlocks.mockRejectedValue(new ManuscriptApiError(0, 'network down'));
    act(() => {
      handle.search.setQuery('cat', FIND_OPTS);
    });
    let outcome: Awaited<ReturnType<typeof handle.search.replaceAll>> | null = null;
    await act(async () => {
      outcome = await handle.search.replaceAll('dog');
    });
    expect(outcome).toEqual({
      ok: false,
      error: "Couldn't save your latest changes before replacing — nothing was changed.",
    });
    // Never snapshotted, never replaced — the dirty text is still there.
    expect(snapshotBeforeReplaceAll).not.toHaveBeenCalled();
    expect(container.querySelector('.ProseMirror')!.textContent).toContain('cat');
  });

  it('I2: a failed POST-replace save reports persistWarning, NOT rollback', async () => {
    const { ref, container } = setupRef([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'cat cat' },
    ]);
    const handle = await readyRef(ref, 'cat cat');
    act(() => {
      handle.search.setQuery('cat', FIND_OPTS);
    });
    // Editor is clean → the pre-flush is a no-op → snapshot succeeds. The
    // post-replace flush is what fails.
    saveBlocks.mockRejectedValue(new ManuscriptApiError(0, 'network down'));
    let outcome: Awaited<ReturnType<typeof handle.search.replaceAll>> | null = null;
    await act(async () => {
      outcome = await handle.search.replaceAll('dog');
    });
    // The replacement DID apply — the outcome must be ok with a persist warning,
    // never a false rollback message.
    expect(outcome).toMatchObject({ ok: true, replaced: 2 });
    expect((outcome as { persistWarning?: string }).persistWarning).toBeTruthy();
    expect(container.querySelector('.ProseMirror')!.textContent).toBe('dog dog');
  });
});
