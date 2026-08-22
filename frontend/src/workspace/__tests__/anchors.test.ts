/**
 * Task 7 — anchor decorations + re-verification policy.
 *
 * A REAL editor (the strict manuscript schema) backs these so decoration
 * positions are checked against actual ProseMirror doc coordinates. Each test
 * pins one clause of the re-verification policy in anchors.ts.
 */
import { describe, it, expect } from 'vitest';
import { Editor } from '@tiptap/core';
import { manuscriptExtensions, blocksToTiptapDoc, type Block } from '../blocks';
import { computeAnchorDecorations } from '../anchors';
import type { Issue, IssueSeverity, IssueAnchor } from '../api';

/** Build an editor over the given blocks with the exact manuscript schema. */
function editorWith(blocks: Block[]): Editor {
  return new Editor({
    extensions: manuscriptExtensions(),
    content: blocksToTiptapDoc(blocks),
  });
}

/** A minimal but honest Issue with an anchor. */
function anchoredIssue(
  id: string,
  anchor: IssueAnchor,
  severity: IssueSeverity = 'must',
): Issue {
  return {
    id,
    review_id: 'r1',
    project_id: 'p1',
    severity,
    dimension: 'prose',
    summary: 'note',
    quote: anchor.matched_text,
    anchor,
    rule_ids: [],
    state: 'open',
    thread: [],
  };
}

/** Decorations from the set, as {from,to,spec} rows. */
function rows(editor: Editor, issues: Issue[]) {
  const { decorations, staleIssueIds } = computeAnchorDecorations(issues, editor.state);
  const found = decorations.find().map((d) => ({
    from: d.from,
    to: d.to,
    spec: d.spec as { issueId: string; severity: string; class: string },
    text: editor.state.doc.textBetween(d.from, d.to),
  }));
  return { found, staleIssueIds };
}

describe('computeAnchorDecorations', () => {
  it('anchor_decoration_positions_from_block_id_and_offsets', () => {
    const editor = editorWith([
      { id: 'blockone0001', type: 'paragraph', origin: 'writer', text: 'Hello world here' },
    ]);
    const issue = anchoredIssue('i1', {
      block_id: 'blockone0001',
      start: 6,
      end: 11,
      matched_text: 'world',
    });

    const { found, staleIssueIds } = rows(editor, [issue]);
    expect(staleIssueIds).toEqual([]);
    expect(found).toHaveLength(1);
    // The decoration covers exactly the anchored span, computed from the block
    // node's position + the character offsets.
    expect(found[0].text).toBe('world');
    expect(found[0].spec.issueId).toBe('i1');
    editor.destroy();
  });

  it('anchor_survives_typing_before_span', () => {
    const editor = editorWith([
      { id: 'blockone0001', type: 'paragraph', origin: 'writer', text: 'Hello world' },
    ]);
    const issue = anchoredIssue('i1', {
      block_id: 'blockone0001',
      start: 6,
      end: 11,
      matched_text: 'world',
    });

    // Type before the span: stored offsets (6,11) no longer slice out "world",
    // but the re-search (step 3) finds it at the shifted offset.
    editor.commands.insertContentAt(1, 'Oh, ');
    expect(editor.state.doc.textBetween(1, editor.state.doc.content.size - 1)).toContain('Oh, Hello world');

    const { found, staleIssueIds } = rows(editor, [issue]);
    expect(staleIssueIds).toEqual([]);
    expect(found).toHaveLength(1);
    expect(found[0].text).toBe('world');
    editor.destroy();
  });

  it('anchor_drops_gracefully_when_block_deleted', () => {
    const editor = editorWith([
      { id: 'blockone0001', type: 'paragraph', origin: 'writer', text: 'Hello world' },
    ]);
    // The anchor names a block that isn't in the document.
    const issue = anchoredIssue('i1', {
      block_id: 'ghostblock99',
      start: 0,
      end: 5,
      matched_text: 'Hello',
    });

    const { found, staleIssueIds } = rows(editor, [issue]);
    expect(found).toHaveLength(0);
    expect(staleIssueIds).toEqual(['i1']);
    editor.destroy();
  });

  it('anchor_drops_when_text_inside_span_changed', () => {
    const editor = editorWith([
      { id: 'blockone0001', type: 'paragraph', origin: 'writer', text: 'Hello world' },
    ]);
    const issue = anchoredIssue('i1', {
      block_id: 'blockone0001',
      start: 6,
      end: 11,
      matched_text: 'world',
    });

    // Rewrite the anchored words themselves → matched_text no longer appears.
    editor.commands.insertContentAt({ from: 7, to: 12 }, 'there');
    expect(editor.state.doc.textBetween(1, editor.state.doc.content.size - 1)).toContain('Hello there');

    const { found, staleIssueIds } = rows(editor, [issue]);
    expect(found).toHaveLength(0);
    expect(staleIssueIds).toEqual(['i1']);
    editor.destroy();
  });

  it('severity_classes_applied', () => {
    const editor = editorWith([
      { id: 'blk1aaaaaaaa', type: 'paragraph', origin: 'writer', text: 'must words here' },
      { id: 'blk2bbbbbbbb', type: 'paragraph', origin: 'writer', text: 'should words here' },
      { id: 'blk3cccccccc', type: 'paragraph', origin: 'writer', text: 'could words here' },
      { id: 'blk4dddddddd', type: 'paragraph', origin: 'writer', text: 'strength words here' },
    ]);
    const issues: Issue[] = [
      anchoredIssue('m', { block_id: 'blk1aaaaaaaa', start: 0, end: 4, matched_text: 'must' }, 'must'),
      anchoredIssue('s', { block_id: 'blk2bbbbbbbb', start: 0, end: 6, matched_text: 'should' }, 'should'),
      anchoredIssue('c', { block_id: 'blk3cccccccc', start: 0, end: 5, matched_text: 'could' }, 'could'),
      anchoredIssue('g', { block_id: 'blk4dddddddd', start: 0, end: 8, matched_text: 'strength' }, 'strength'),
    ];

    const { found, staleIssueIds } = rows(editor, issues);
    expect(staleIssueIds).toEqual([]);
    const classById = Object.fromEntries(found.map((f) => [f.spec.issueId, f.spec.class]));
    expect(classById).toEqual({
      m: 'bp-anchor-must',
      s: 'bp-anchor-should',
      c: 'bp-anchor-could',
      g: 'bp-anchor-strength',
    });
    editor.destroy();
  });
});
