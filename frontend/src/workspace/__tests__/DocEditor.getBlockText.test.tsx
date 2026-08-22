/**
 * GW 3.3 §5.2 — getBlockText(id): the whole text of one block by id, through
 * the manuscript instance's handle (PR 3's commit-section verb consumes it).
 * Kept out of ManuscriptEditor.test.tsx so that golden file stays byte-unchanged.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, waitFor, screen, cleanup } from '@testing-library/react';
import { ManuscriptEditor, type ManuscriptEditorHandle } from '../ManuscriptEditor';
import type { Block } from '../blocks';
import type { Manuscript } from '../api';
import * as api from '../api';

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

beforeEach(() => {
  saveBlocks.mockResolvedValue(manuscript([]));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('DocEditor handle — getBlockText', () => {
  it('returns_the_whole_block_text_by_id_and_null_for_unknown_ids', async () => {
    getManuscript.mockResolvedValue(
      manuscript([
        { id: 'aaaaaaaaaaaa', type: 'heading', origin: 'writer', text: 'Chapter One', level: 1 },
        { id: 'bbbbbbbbbbbb', type: 'paragraph', origin: 'ai_draft', text: 'It was a dark and stormy night.' },
      ]),
    );
    const ref = { current: null as ManuscriptEditorHandle | null };
    render(<ManuscriptEditor ref={ref} projectId="p1" />);
    await waitFor(() => expect(ref.current).toBeTruthy());
    await screen.findByText('It was a dark and stormy night.');

    // Whole block text, for paragraph AND heading nodes.
    expect(ref.current!.getBlockText('bbbbbbbbbbbb')).toBe('It was a dark and stormy night.');
    expect(ref.current!.getBlockText('aaaaaaaaaaaa')).toBe('Chapter One');
    // Honest miss: unknown id → null, never '' (PR 3 must distinguish
    // "block gone" from "block empty").
    expect(ref.current!.getBlockText('nosuchblock1')).toBeNull();
  });
});
