/**
 * GW3.3 Task 3a-3 — ConceptDocEditor.
 *
 * The concept instance of the shared DocEditor core (§5.2/§5.4/§5.5). Like the
 * ManuscriptEditor suite these run a REAL TipTap editor over the concept schema
 * (conceptExtensions) — only the api module is mocked. They pin the concept's
 * own contract on top of the core: the token is ALWAYS threaded (PUT
 * /story/concept/blocks REQUIRES expected_updated_at), the adapter self-heals a
 * token-less save by re-reading the doc, 409 rebases once then names the concept
 * in its banner, teardown flushes, multi-paragraph paste yields separate blocks
 * with no embedded newlines (the paste splitter's successor), the "# " input
 * rule makes headings, AI blocks keep their tint attr, and every node carries
 * the live data-pid + data-doc="concept" identity.
 *
 * Nothing in the app mounts this component yet (build-then-swap, PR 3a) — these
 * tests are the only thing that exercises it until the PR 3b galley swap.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, act, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import { ConceptDocEditor, type ConceptDocEditorHandle } from '../ConceptDocEditor';
import { ManuscriptApiError } from '../api';
import type { Block } from '../blocks';
import type { ConceptDoc, DocVersion } from '../api';
import * as api from '../api';

// Mock the HTTP layer only; keep the real error class + everything else.
vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    getConcept: vi.fn(),
    saveConceptBlocks: vi.fn(),
    createSnapshot: vi.fn(),
    snapshotBeforeReplaceAll: vi.fn(),
  };
});

const getConcept = vi.mocked(api.getConcept);
const saveConceptBlocks = vi.mocked(api.saveConceptBlocks);
const createSnapshot = vi.mocked(api.createSnapshot);
const snapshotBeforeReplaceAll = vi.mocked(api.snapshotBeforeReplaceAll);

function concept(blocks: Block[], over: Partial<ConceptDoc> = {}): ConceptDoc {
  return {
    id: 'c1',
    project_id: 'p1',
    kind: 'concept',
    blocks,
    beats: [],
    source_session_ids: [],
    word_count: 0,
    updated_at: new Date().toISOString(),
    ...over,
  };
}

function docVersion(over: Partial<DocVersion> = {}): DocVersion {
  return {
    id: 'v1',
    document_id: 'c1',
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
  getConcept.mockResolvedValue(concept(blocks));
  const utils = render(
    <ConceptDocEditor
      projectId="p1"
      debounceMs={props.debounceMs ?? 800}
      onEditorReady={(e) => {
        ref.editor = e;
      }}
    />,
  );
  return { ...utils, getEditor: () => ref.editor };
}

/** Render with an imperative handle + editor (the restore / self-heal tests). */
function setupHandle(props: { debounceMs?: number } = {}) {
  const handle: { current: ConceptDocEditorHandle | null } = { current: null };
  const ref: { editor: Editor | null } = { editor: null };
  const utils = render(
    <ConceptDocEditor
      ref={handle}
      projectId="p1"
      debounceMs={props.debounceMs ?? 800}
      onEditorReady={(e) => {
        ref.editor = e;
      }}
    />,
  );
  return { ...utils, handle, getEditor: () => ref.editor };
}

/** Wait until the concept has loaded and the editor is editable. */
async function ready(getEditor: () => Editor | null) {
  await waitFor(() => {
    const e = getEditor();
    expect(e).toBeTruthy();
    expect(e!.isEditable).toBe(true);
  });
  return getEditor()!;
}

/** The blocks argument of the Nth (0-based) saveConceptBlocks call. */
function savedConceptBlocks(n: number): Block[] {
  return saveConceptBlocks.mock.calls[n][1] as Block[];
}

beforeEach(() => {
  saveConceptBlocks.mockResolvedValue(concept([]));
  createSnapshot.mockResolvedValue(docVersion());
  snapshotBeforeReplaceAll.mockResolvedValue(docVersion());
});

afterEach(() => {
  // Unmount FIRST: the editor's unmount flush fires a PUT for any dirty doc,
  // and that call must land before we wipe mock state.
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('ConceptDocEditor — load / empty / error', () => {
  it('renders concept blocks as real nodes (heading, no raw #)', async () => {
    const { container, getEditor } = setup([
      { id: 'aaaaaaaaaaaa', type: 'heading', origin: 'writer', text: 'The premise', level: 1 },
      { id: 'bbbbbbbbbbbb', type: 'paragraph', origin: 'writer', text: 'A lighthouse keeper loses the light.' },
    ]);
    await ready(getEditor);

    // Scope to the EDITOR content — the paper header renders its own <h1>Concept</h1>.
    await waitFor(() => expect(container.querySelector('.ProseMirror h1')).toBeInTheDocument());
    expect(container.querySelector('.ProseMirror h1')).toHaveTextContent('The premise');
    expect(screen.getByText('A lighthouse keeper loses the light.')).toBeInTheDocument();
    expect(container.querySelector('.ProseMirror')!.textContent).not.toContain('#');
  });

  it('renders the concept paper header, not a galley empty card, on an empty doc', async () => {
    const { container, getEditor } = setup([]);
    await ready(getEditor);

    // The editor mounts editable with the Placeholder — the retired empty card
    // (bp-concept-empty / bp-concept-write-own) never renders.
    expect(screen.queryByTestId('bp-concept-empty')).toBeNull();
    expect(screen.queryByTestId('bp-concept-write-own')).toBeNull();
    // The concept's own paper header is present.
    expect(container.querySelector('.bp-ms-head h1')).toHaveTextContent('Concept');
    // The Placeholder copy is wired onto the empty node.
    expect(container.querySelector('[data-placeholder]')?.getAttribute('data-placeholder')).toBe(
      'No concept yet — shape it here, or ask for one at the table.',
    );
  });

  it('shows the concept skeleton while the load is pending', async () => {
    let resolve!: (c: ConceptDoc) => void;
    getConcept.mockReturnValue(new Promise<ConceptDoc>((r) => { resolve = r; }));
    render(<ConceptDocEditor projectId="p1" />);

    expect(await screen.findByTestId('bp-concept-editor-skeleton')).toBeInTheDocument();

    await act(async () => {
      resolve(concept([]));
      await Promise.resolve();
    });
    await waitFor(() => expect(screen.queryByTestId('bp-concept-editor-skeleton')).toBeNull());
  });

  it('shows the concept load-error slot and Try again refetches', async () => {
    getConcept
      .mockRejectedValueOnce(new ManuscriptApiError(500, 'boom'))
      .mockResolvedValue(concept([]));
    render(<ConceptDocEditor projectId="p1" />);

    const slot = await screen.findByTestId('bp-concept-editor-slot');
    expect(slot).toHaveTextContent("This concept wouldn't load.");
    expect(getConcept).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    await waitFor(() => expect(getConcept).toHaveBeenCalledTimes(2));
    // The retry succeeds → the error slot yields to the editor bar.
    await waitFor(() => expect(screen.queryByText("This concept wouldn't load.")).toBeNull());
  });
});

describe('ConceptDocEditor — the required save token (§5.4)', () => {
  it('first autosave sends the updated_at token — 3-arg, always', async () => {
    getConcept.mockResolvedValue(concept([], { updated_at: 'TOK0' }));
    const ref: { editor: Editor | null } = { editor: null };
    render(
      <ConceptDocEditor projectId="p1" debounceMs={800} onEditorReady={(e) => { ref.editor = e; }} />,
    );
    const editor = await ready(() => ref.editor);

    vi.useFakeTimers();
    act(() => {
      editor.chain().focus().insertContent('A concept, forming.').run();
    });
    act(() => {
      vi.advanceTimersByTime(801);
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(saveConceptBlocks).toHaveBeenCalledTimes(1);
    // The 3rd arg is the required token — never omitted (PUT would 422 without it).
    expect(saveConceptBlocks).toHaveBeenCalledWith('p1', expect.any(Array), 'TOK0');
    expect(typeof saveConceptBlocks.mock.calls[0][2]).toBe('string');
  });

  it('carries the response token forward on the next save', async () => {
    getConcept.mockResolvedValue(concept([], { updated_at: 'TOK0' }));
    saveConceptBlocks
      .mockResolvedValueOnce(concept([], { updated_at: 'TOK1' }))
      .mockResolvedValue(concept([], { updated_at: 'TOK2' }));
    const ref: { editor: Editor | null } = { editor: null };
    render(
      <ConceptDocEditor projectId="p1" debounceMs={20} onEditorReady={(e) => { ref.editor = e; }} />,
    );
    const editor = await ready(() => ref.editor);

    act(() => {
      editor.chain().focus().insertContent('one').run();
    });
    await waitFor(() => expect(saveConceptBlocks).toHaveBeenCalledTimes(1));
    expect(saveConceptBlocks.mock.calls[0][2]).toBe('TOK0');

    act(() => {
      editor.chain().focus('end').insertContent(' two').run();
    });
    await waitFor(() => expect(saveConceptBlocks).toHaveBeenCalledTimes(2));
    expect(saveConceptBlocks.mock.calls[1][2]).toBe('TOK1');
  });

  it('self-heals a token-less save: re-reads the doc so the PUT is never token-undefined', async () => {
    // applyBlocks WITHOUT a token (a History restore's compat path) clears the token,
    // so the next core save calls save(pid, blocks) 2-arg. The concept adapter
    // must re-read getConcept and send ITS fresh token — never undefined.
    getConcept
      .mockResolvedValueOnce(concept([], { updated_at: 'TOK0' })) // load
      .mockResolvedValueOnce(concept([], { updated_at: 'HEALTOK' })); // self-heal re-read
    const { handle, getEditor } = setupHandle({ debounceMs: 20 });
    const editor = await ready(getEditor);

    act(() => {
      handle.current!.applyBlocks([
        { id: 'r1r1r1r1r1r1', type: 'paragraph', origin: 'writer', text: 'restored line' },
      ]);
    });
    act(() => {
      editor.chain().focus('end').insertContent(' — edited').run();
    });

    await waitFor(() => expect(saveConceptBlocks).toHaveBeenCalled());
    // The self-heal re-read happened, and the PUT carried its token.
    expect(getConcept).toHaveBeenCalledTimes(2);
    const lastCall = saveConceptBlocks.mock.calls.at(-1)!;
    expect(lastCall[2]).toBe('HEALTOK');
    // Not a single save ever went out without a string token.
    expect(saveConceptBlocks.mock.calls.every((c) => typeof c[2] === 'string')).toBe(true);
  });
});

describe('ConceptDocEditor — 409 rebase + conflict (§5.4)', () => {
  it('rebases once over the refetched concept and keeps the appended AI block', async () => {
    const writerBlock: Block = {
      id: 'w1aaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'The keeper.',
    };
    const aiBlock: Block = {
      id: 'ai1bbbbbbbbb', type: 'paragraph', origin: 'ai_draft', text: 'A crystallized beat.',
    };
    getConcept
      .mockResolvedValueOnce(concept([writerBlock], { updated_at: 'TOK0' }))
      .mockResolvedValueOnce(concept([writerBlock, aiBlock], { updated_at: 'TOK1' }));
    saveConceptBlocks
      .mockRejectedValueOnce(new ManuscriptApiError(409, 'concept changed under you — reload'))
      .mockImplementationOnce(async (_pid, blocks) =>
        concept(blocks as Block[], { updated_at: 'TOK2' }),
      );

    const ref: { editor: Editor | null } = { editor: null };
    render(
      <ConceptDocEditor projectId="p1" debounceMs={20} onEditorReady={(e) => { ref.editor = e; }} />,
    );
    const editor = await ready(() => ref.editor);

    act(() => {
      editor.chain().focus('end').insertContent(' Then dark.').run();
    });

    await waitFor(() => expect(saveConceptBlocks).toHaveBeenCalledTimes(2));
    expect(saveConceptBlocks.mock.calls[0][2]).toBe('TOK0');
    expect(saveConceptBlocks.mock.calls[1][2]).toBe('TOK1');
    const retried = savedConceptBlocks(1);
    expect(retried.some((b) => b.id === aiBlock.id)).toBe(true);
    expect(retried.find((b) => b.id === writerBlock.id)?.text).toContain('Then dark.');
    await waitFor(() => expect(editor.getText()).toContain('A crystallized beat.'));
    await waitFor(() =>
      expect(screen.getByTestId('bp-concept-save-state')).toHaveTextContent('Saved'),
    );
    expect(screen.queryByTestId('bp-concept-save-banner')).toBeNull();
  });

  it('a second 409 surfaces the concept conflict banner (names the concept)', async () => {
    const writerBlock: Block = {
      id: 'w1aaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'Line one.',
    };
    getConcept
      .mockResolvedValueOnce(concept([writerBlock], { updated_at: 'TOK0' }))
      .mockResolvedValueOnce(concept([writerBlock], { updated_at: 'TOK1' }));
    saveConceptBlocks
      .mockRejectedValueOnce(new ManuscriptApiError(409, 'concept changed under you'))
      .mockRejectedValueOnce(new ManuscriptApiError(409, 'concept changed under you'));

    const ref: { editor: Editor | null } = { editor: null };
    render(
      <ConceptDocEditor projectId="p1" debounceMs={20} onEditorReady={(e) => { ref.editor = e; }} />,
    );
    const editor = await ready(() => ref.editor);

    act(() => {
      editor.chain().focus('end').insertContent(' edit').run();
    });

    const banner = await screen.findByTestId('bp-concept-save-banner');
    // The concept names ITSELF in the conflict copy, not "manuscript".
    expect(banner).toHaveTextContent(/the concept changed under you/i);
    expect(saveConceptBlocks).toHaveBeenCalledTimes(2);
  });
});

describe('ConceptDocEditor — teardown + paste + editor affordances', () => {
  it('flushes a dirty doc on unmount, with the token', async () => {
    const { getEditor, unmount } = setup([], { debounceMs: 60_000 });
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('Words typed then abandoned').run();
    });
    expect(saveConceptBlocks).not.toHaveBeenCalled();

    unmount();

    expect(saveConceptBlocks).toHaveBeenCalledTimes(1);
    expect(savedConceptBlocks(0).some((b) => b.text.includes('Words typed then abandoned'))).toBe(true);
    // Teardown PUT still carries a token (never a bare unconditional PUT).
    expect(typeof saveConceptBlocks.mock.calls[0][2]).toBe('string');
  });

  it('multi-paragraph paste yields separate blocks with no embedded newlines', async () => {
    // The TipTap path replaces the old splitParagraphs textarea splitter: pasted
    // paragraphs arrive as distinct nodes, each its own block with a fresh id and
    // never a "\n"-bearing text field.
    const { getEditor } = setup([], { debounceMs: 20 });
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('<p>Alpha</p><p>Bravo</p><p>Charlie</p>').run();
    });

    await waitFor(() => expect(saveConceptBlocks).toHaveBeenCalled());
    const blocks = savedConceptBlocks(saveConceptBlocks.mock.calls.length - 1);
    // Three distinct paragraph blocks, one per pasted paragraph.
    expect(blocks.filter((b) => ['Alpha', 'Bravo', 'Charlie'].includes(b.text))).toHaveLength(3);
    // No block text carries a newline — the splitter's whole job, now native.
    expect(blocks.every((b) => !b.text.includes('\n'))).toBe(true);
    // Fresh unique 12-hex ids on the new nodes (blockIdStamp).
    const ids = blocks.map((b) => b.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(blocks.filter((b) => b.text).every((b) => /^[0-9a-f]{12}$/.test(b.id))).toBe(true);
  });

  it('X1: a hard-wrapped PLAIN-TEXT paste lands as ONE block, not N one-liners', async () => {
    // The concept schema has no hard_break node, so the default plain-text paste
    // would split on EVERY newline; conceptPasteParser's clipboardTextParser joins
    // soft-wraps instead. Drive the REAL registered parser (the paste path) then
    // apply the slice.
    const { getEditor } = setup([], { debounceMs: 20 });
    const editor = await ready(getEditor);
    const parse = editor.view.someProp('clipboardTextParser');
    expect(parse).toBeDefined();

    act(() => {
      const slice = parse!(
        'The keeper watched the light\nsweep the black water\nuntil dawn.',
        editor.state.selection.$from,
        true,
        editor.view,
      );
      editor.view.dispatch(editor.state.tr.replaceSelection(slice));
    });

    await waitFor(() => expect(saveConceptBlocks).toHaveBeenCalled());
    const blocks = savedConceptBlocks(saveConceptBlocks.mock.calls.length - 1);
    const nonEmpty = blocks.filter((b) => b.text.trim());
    expect(nonEmpty).toHaveLength(1);
    expect(nonEmpty[0].text).toBe(
      'The keeper watched the light sweep the black water until dawn.',
    );
    expect(blocks.every((b) => !b.text.includes('\n'))).toBe(true);
  });

  it('X1: a blank-line-separated PLAIN-TEXT paste lands as separate blocks', async () => {
    const { getEditor } = setup([], { debounceMs: 20 });
    const editor = await ready(getEditor);
    const parse = editor.view.someProp('clipboardTextParser')!;

    act(() => {
      const slice = parse(
        'First para line one\nline two\n\nSecond para',
        editor.state.selection.$from,
        true,
        editor.view,
      );
      editor.view.dispatch(editor.state.tr.replaceSelection(slice));
    });

    await waitFor(() => expect(saveConceptBlocks).toHaveBeenCalled());
    const blocks = savedConceptBlocks(saveConceptBlocks.mock.calls.length - 1);
    const texts = blocks.filter((b) => b.text.trim()).map((b) => b.text);
    expect(texts).toEqual(['First para line one line two', 'Second para']);
  });

  it('the "# " markdown input rule creates a level-1 heading', async () => {
    const { getEditor } = setup([]);
    const editor = await ready(getEditor);

    act(() => {
      editor.chain().focus().insertContent('#').run();
      const { from } = editor.state.selection;
      // Fire the space through handleTextInput so the input-rules plugin sees
      // "# " and converts the block — insertContent alone bypasses input rules.
      editor.view.someProp('handleTextInput', (handler) =>
        handler(editor.view, from, from, ' '),
      );
    });

    const first = editor.state.doc.firstChild;
    expect(first?.type.name).toBe('heading');
    expect(first?.attrs.level).toBe(1);
  });

  it('an ai_draft block keeps its data-origin tint attr inside .bp-editor', async () => {
    const { container, getEditor } = setup([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'ai_draft', text: 'AI drafted the concept.' },
    ]);
    await ready(getEditor);

    // The tint CSS keys on `.bp-editor .ProseMirror [data-origin="ai_draft"]`;
    // assert the attribute (the paint is CSS, not under test).
    expect(container.querySelector('.bp-editor [data-origin="ai_draft"]')).toBeInTheDocument();
  });

  it('every mounted node carries the live data-pid + data-doc="concept" identity', async () => {
    const { container, getEditor } = setup([
      { id: 'c7c7c7c7c7c7', type: 'paragraph', origin: 'writer', text: 'A quotable concept line.' },
    ]);
    await ready(getEditor);

    const node = container.querySelector<HTMLElement>('.bp-editor [data-pid]');
    expect(node).toBeInTheDocument();
    expect(node!.getAttribute('data-pid')).toBe('c7c7c7c7c7c7');
    expect(node!.getAttribute('data-block-id')).toBe('c7c7c7c7c7c7');
    expect(node!.getAttribute('data-doc')).toBe('concept');
  });
});
