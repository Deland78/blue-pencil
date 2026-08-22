/**
 * Task 5 — Block[] <-> TipTap JSON conversion round-trip contract.
 *
 * These tests use a REAL TipTap Editor (the spike construction pattern) so we
 * verify the actual ProseMirror schema preserves our custom node attributes
 * (`origin`, `blockId`) and heading `level` through a full
 * blocks -> doc -> Editor -> getJSON -> blocks cycle. No mocking of TipTap.
 *
 * Stable block ids are what Phase-2 comment anchoring binds to, so ids must
 * survive the round trip and must NOT be regenerated for a block that already
 * has one.
 */
import { describe, it, expect } from 'vitest';
import { Editor } from '@tiptap/core';
import Document from '@tiptap/extension-document';
import Text from '@tiptap/extension-text';
import {
  blocksToTiptapDoc,
  tiptapDocToBlocks,
  paragraphWithOrigin,
  headingWithOrigin,
  manuscriptExtensions,
  conceptExtensions,
  splitPastedParagraphs,
  type Block,
} from '../blocks';

/** Render blocks in a real editor and return the data-origin attr per node. */
function renderedOrigins(blocks: Array<Partial<Block> & { id: string; type: 'paragraph' | 'heading' }>): string[] {
  const editor = new Editor({
    extensions: manuscriptExtensions(),
    content: blocksToTiptapDoc(blocks as Block[]),
  });
  const nodes = Array.from(
    (editor.view.dom as HTMLElement).querySelectorAll('[data-origin]'),
  ) as HTMLElement[];
  const origins = nodes.map((n) => n.getAttribute('data-origin') ?? '');
  editor.destroy();
  return origins;
}

/** Build a doc from blocks, load it into a real editor, read it back out. */
function roundTrip(blocks: Block[]): Block[] {
  const doc = blocksToTiptapDoc(blocks);
  const editor = new Editor({
    extensions: [Document, Text, paragraphWithOrigin, headingWithOrigin],
    content: doc,
  });
  const json = editor.getJSON();
  editor.destroy();
  return tiptapDocToBlocks(json);
}

describe('blocks <-> tiptap conversion', () => {
  it('blocks_to_tiptap_and_back_is_lossless_for_paragraphs_and_headings', () => {
    const blocks: Block[] = [
      { id: 'aaaaaaaaaaaa', type: 'heading', origin: 'writer', text: 'Chapter One', level: 1 },
      { id: 'bbbbbbbbbbbb', type: 'paragraph', origin: 'writer', text: 'It was a dark and stormy night.' },
      { id: 'cccccccccccc', type: 'heading', origin: 'ai_draft', text: 'A Subsection', level: 2 },
      { id: 'dddddddddddd', type: 'paragraph', origin: 'ai_draft', text: 'The rain fell in sheets.' },
      // empty paragraph edge case: TipTap has no text node for an empty block
      { id: 'eeeeeeeeeeee', type: 'paragraph', origin: 'writer', text: '' },
    ];

    const result = roundTrip(blocks);
    expect(result).toEqual(blocks);
  });

  it('origin_attr_survives_round_trip', () => {
    const blocks: Block[] = [
      { id: 'a1a1a1a1a1a1', type: 'paragraph', origin: 'writer', text: 'Human wrote this.' },
      { id: 'b2b2b2b2b2b2', type: 'paragraph', origin: 'ai_draft', text: 'AI drafted this.' },
      { id: 'c3c3c3c3c3c3', type: 'heading', origin: 'ai_edit', text: 'AI heading', level: 3 },
    ];

    const result = roundTrip(blocks);
    expect(result.map((b) => b.origin)).toEqual(['writer', 'ai_draft', 'ai_edit']);
  });

  it('block_id_survives_round_trip', () => {
    const blocks: Block[] = [
      { id: '111111111111', type: 'paragraph', origin: 'writer', text: 'First.' },
      { id: '222222222222', type: 'heading', origin: 'writer', text: 'Middle', level: 2 },
      { id: '333333333333', type: 'paragraph', origin: 'ai_draft', text: 'Last.' },
    ];

    const doc = blocksToTiptapDoc(blocks);
    const editor = new Editor({
      extensions: [Document, Text, paragraphWithOrigin, headingWithOrigin],
      content: doc,
    });
    const json = editor.getJSON();
    editor.destroy();

    // ids carried through as node attributes, unchanged.
    expect(tiptapDocToBlocks(json).map((b) => b.id)).toEqual([
      '111111111111',
      '222222222222',
      '333333333333',
    ]);

    // Converting the SAME doc twice yields identical ids — existing ids are
    // never regenerated (autosave must not thrash Phase-2 anchors).
    const first = tiptapDocToBlocks(json).map((b) => b.id);
    const second = tiptapDocToBlocks(json).map((b) => b.id);
    expect(first).toEqual(second);
  });

  it('generates a 12-hex id only for a node with no blockId (new editor node)', () => {
    // A node created inside the editor has no blockId attr yet.
    const doc = {
      type: 'doc',
      content: [
        { type: 'paragraph', content: [{ type: 'text', text: 'freshly typed' }] },
      ],
    };
    const blocks = tiptapDocToBlocks(doc);
    expect(blocks).toHaveLength(1);
    expect(blocks[0].id).toMatch(/^[0-9a-f]{12}$/);
    expect(blocks[0].text).toBe('freshly typed');
  });

  it('duplicate_block_ids_are_deduped_on_conversion', () => {
    // ProseMirror copy/paste preserves attrs (in-editor slices carry attrs;
    // cross-surface paste re-imports data-block-id via parseHTML), so a pasted
    // paragraph arrives with the SAME blockId as the original. The FIRST
    // occurrence keeps its id (Phase-2 anchors bind to it); the pasted copy is
    // new content and must get a fresh id — duplicates in Mongo would make
    // comment anchors ambiguous.
    const doc = {
      type: 'doc',
      content: [
        {
          type: 'paragraph',
          attrs: { origin: 'writer', blockId: 'deadbeef0001' },
          content: [{ type: 'text', text: 'original paragraph' }],
        },
        {
          type: 'paragraph',
          attrs: { origin: 'writer', blockId: 'deadbeef0001' },
          content: [{ type: 'text', text: 'pasted copy' }],
        },
      ],
    };

    const blocks = tiptapDocToBlocks(doc);
    expect(blocks).toHaveLength(2);
    expect(blocks[0].id).toBe('deadbeef0001'); // first occurrence unchanged
    expect(blocks[1].id).not.toBe('deadbeef0001'); // pasted copy re-identified
    expect(blocks[1].id).toMatch(/^[0-9a-f]{12}$/);
    expect(new Set(blocks.map((b) => b.id)).size).toBe(2); // all ids distinct
  });

  it('mark_split_text_nodes_are_concatenated', () => {
    // Marks (bold/italic) split a paragraph into multiple text children.
    // Conversion must join ALL of them — regressing to content[0].text is the
    // exact text-loss bug this module guards against.
    const doc = {
      type: 'doc',
      content: [
        {
          type: 'paragraph',
          attrs: { origin: 'writer', blockId: 'abcabcabcabc' },
          content: [
            { type: 'text', text: 'He was ' },
            { type: 'text', text: 'not', marks: [{ type: 'bold' }] },
            { type: 'text', text: ' here' },
          ],
        },
      ],
    };

    const blocks = tiptapDocToBlocks(doc);
    expect(blocks).toHaveLength(1);
    expect(blocks[0].text).toBe('He was not here');
  });

  it('origin_values_render_data_origin_attrs', () => {
    // The two AI flavours each render their own data-origin attr (the CSS tints
    // ai_draft and ai_edit differently); writer renders writer.
    const origins = renderedOrigins([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'mine' },
      { id: 'bbbbbbbbbbbb', type: 'paragraph', origin: 'ai_draft', text: 'drafted' },
      { id: 'cccccccccccc', type: 'paragraph', origin: 'ai_edit', text: 'edited' },
    ]);
    expect(origins).toEqual(['writer', 'ai_draft', 'ai_edit']);
  });

  it('legacy_ai_maps_to_ai_draft_on_load', () => {
    // A block still carrying the legacy single "ai" origin (pre-Task-9 backend
    // read paths) loads as ai_draft — both in the attrs and back out to blocks.
    const doc = blocksToTiptapDoc([
      { id: 'legacyaiaiaii', type: 'paragraph', origin: 'ai' as unknown as Block['origin'], text: 'old AI text' },
    ]);
    const firstNode = (doc.content ?? [])[0];
    expect(firstNode.attrs?.origin).toBe('ai_draft');

    const editor = new Editor({ extensions: manuscriptExtensions(), content: doc });
    const blocks = tiptapDocToBlocks(editor.getJSON());
    editor.destroy();
    expect(blocks[0].origin).toBe('ai_draft');
  });

  it('raw_legacy_ai_from_any_read_path_gets_ai_draft_treatment', () => {
    // Whatever a read path serves — the legacy "ai" OR an unknown string the
    // frontend has never heard of — renders with the ai_draft treatment so no
    // AI text ever shows up untinted.
    const origins = renderedOrigins([
      { id: 'rawaiaiaiaia', type: 'paragraph', origin: 'ai' as unknown as Block['origin'], text: 'legacy ai' },
      { id: 'unknownxxxxx', type: 'paragraph', origin: 'ai_suggested' as unknown as Block['origin'], text: 'unknown origin' },
    ]);
    expect(origins).toEqual(['ai_draft', 'ai_draft']);
  });

  it('round-trips an empty paragraph to text ""', () => {
    const blocks: Block[] = [
      { id: 'f0f0f0f0f0f0', type: 'paragraph', origin: 'writer', text: '' },
    ];
    const result = roundTrip(blocks);
    expect(result).toEqual([
      { id: 'f0f0f0f0f0f0', type: 'paragraph', origin: 'writer', text: '' },
    ]);
  });
});

// ---------------------------------------------------------------------------
// GW3.3 Task 3a-1 — the concept node schema (conceptExtensions).
//
// The concept editor reuses the blocks.ts conversion but stamps a SECOND
// identity attribute on every node: data-pid (mirroring data-block-id) plus a
// constant data-doc="concept". That is the load-bearing §5.3 contract:
// useTextSelection.hostFor resolves the [data-pid] branch first, so a concept
// selection reads {doc:'concept', blockId:null, pid} (today's exact
// ConceptGalleyDoc identity) and gotoCite's one-element two-attr selector
// matches. The manuscript factories above are byte-unchanged — this variant is
// a sibling, not an edit (that suite passing UNMODIFIED is the byte-unchanged
// gate).
// ---------------------------------------------------------------------------

/** Per-node DOM attribute maps for a concept doc rendered in a real editor. */
function conceptRenderedAttrs(blocks: Block[]): Array<{
  tag: string;
  origin: string | null;
  blockId: string | null;
  pid: string | null;
  doc: string | null;
}> {
  const editor = new Editor({
    extensions: conceptExtensions(),
    content: blocksToTiptapDoc(blocks),
  });
  const nodes = Array.from(
    (editor.view.dom as HTMLElement).querySelectorAll('[data-block-id]'),
  ) as HTMLElement[];
  const out = nodes.map((n) => ({
    tag: n.tagName.toLowerCase(),
    origin: n.getAttribute('data-origin'),
    blockId: n.getAttribute('data-block-id'),
    pid: n.getAttribute('data-pid'),
    doc: n.getAttribute('data-doc'),
  }));
  editor.destroy();
  return out;
}

/** Round-trip concept blocks through a real concept-schema editor. */
function conceptRoundTrip(blocks: Block[]): Block[] {
  const editor = new Editor({
    extensions: conceptExtensions(),
    content: blocksToTiptapDoc(blocks),
  });
  const json = editor.getJSON();
  editor.destroy();
  return tiptapDocToBlocks(json);
}

describe('concept node schema (conceptExtensions)', () => {
  it('stamps data-pid === data-block-id and a constant data-doc="concept" per node', () => {
    const attrs = conceptRenderedAttrs([
      { id: 'c1c1c1c1c1c1', type: 'heading', origin: 'writer', text: 'The setup', level: 1 },
      { id: 'c2c2c2c2c2c2', type: 'paragraph', origin: 'ai_draft', text: 'A drafted beat.' },
    ]);
    expect(attrs).toHaveLength(2);
    for (const a of attrs) {
      // The load-bearing identity: pid mirrors block-id, doc names the concept.
      expect(a.pid).toBe(a.blockId);
      expect(a.doc).toBe('concept');
      // origin still rendered — the blue-pencil tint contract is shared.
      expect(a.origin).toBeTruthy();
    }
    expect(attrs[0].blockId).toBe('c1c1c1c1c1c1');
    expect(attrs[0].pid).toBe('c1c1c1c1c1c1');
    expect(attrs[1].blockId).toBe('c2c2c2c2c2c2');
    expect(attrs[1].pid).toBe('c2c2c2c2c2c2');
    expect(attrs[0].origin).toBe('writer');
    expect(attrs[1].origin).toBe('ai_draft');
  });

  it('renders headings as real h1/h2/h3 nodes (concept levels 1-3)', () => {
    const attrs = conceptRenderedAttrs([
      { id: 'aaaaaaaaaaaa', type: 'heading', origin: 'writer', text: 'One', level: 1 },
      { id: 'bbbbbbbbbbbb', type: 'heading', origin: 'writer', text: 'Two', level: 2 },
      { id: 'cccccccccccc', type: 'heading', origin: 'writer', text: 'Three', level: 3 },
    ]);
    expect(attrs.map((a) => a.tag)).toEqual(['h1', 'h2', 'h3']);
    // No raw '#' leaks — headings are real nodes.
    for (const a of attrs) expect(a.doc).toBe('concept');
  });

  it('round-trips id/origin/level/text losslessly through the concept schema', () => {
    const blocks: Block[] = [
      { id: 'aaaaaaaaaaaa', type: 'heading', origin: 'writer', text: 'Chapter One', level: 1 },
      { id: 'bbbbbbbbbbbb', type: 'paragraph', origin: 'writer', text: 'It was a dark and stormy night.' },
      { id: 'cccccccccccc', type: 'heading', origin: 'ai_draft', text: 'A Subsection', level: 2 },
      { id: 'dddddddddddd', type: 'paragraph', origin: 'ai_edit', text: 'The rain fell in sheets.' },
      // empty paragraph edge — TipTap has no text node for an empty block.
      { id: 'eeeeeeeeeeee', type: 'paragraph', origin: 'writer', text: '' },
    ];
    expect(conceptRoundTrip(blocks)).toEqual(blocks);
  });

  it('never leaks the editor-only docTag attr into a serialized Block', () => {
    // tiptapDocToBlocks builds a Block from id/type/origin/level/text only — the
    // concept's data-doc attr is editor-only and must never surface as a field.
    const [block] = conceptRoundTrip([
      { id: 'aaaaaaaaaaaa', type: 'paragraph', origin: 'writer', text: 'plain' },
    ]);
    expect(Object.keys(block).sort()).toEqual(['id', 'origin', 'text', 'type']);
  });
});

// ---------------------------------------------------------------------------
// GW3.3 X1 — the concept plain-text paste splitter. Resurrects the retired
// galley/splitParagraphs cases: soft-wrap join (single newline → space), split
// only on a BLANK line, over Python str.splitlines()'s full boundary set —
// so a hard-wrapped .txt/email paste doesn't explode into one-line blocks.
// (Paste-level wiring is covered in ConceptDocEditor.test.tsx via the editor's
// registered clipboardTextParser.)
// ---------------------------------------------------------------------------
describe('splitPastedParagraphs (X1)', () => {
  it('splits on a blank line into separate paragraphs', () => {
    expect(splitPastedParagraphs('Para one.\n\nPara two.')).toEqual(['Para one.', 'Para two.']);
  });

  it('merges a single newline (soft wrap) with a space', () => {
    expect(splitPastedParagraphs('line a\nline b')).toEqual(['line a line b']);
  });

  it('handles CRLF and trims each line', () => {
    expect(splitPastedParagraphs('  A \r\n\r\n  B  ')).toEqual(['A', 'B']);
  });

  it('drops empty fragments and returns [] for whitespace-only', () => {
    expect(splitPastedParagraphs('')).toEqual([]);
    expect(splitPastedParagraphs('\n\n')).toEqual([]);
  });

  it('leaves a single-paragraph string as one entry', () => {
    expect(splitPastedParagraphs('just one paragraph')).toEqual(['just one paragraph']);
  });

  it('treats every Python-splitlines break as a line break', () => {
    expect(splitPastedParagraphs('a\fb')).toEqual(['a b']);        // form feed = soft wrap
    expect(splitPastedParagraphs('a\u2028b')).toEqual(['a b']);    // LINE SEPARATOR
    expect(splitPastedParagraphs('a\x85\x85b')).toEqual(['a', 'b']); // NEL blank line = split
    expect(splitPastedParagraphs('a\vb')).toEqual(['a b']);        // vertical tab
  });
});
