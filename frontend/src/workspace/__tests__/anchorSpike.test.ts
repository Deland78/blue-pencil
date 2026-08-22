/**
 * Phase 1 gating spike: comment anchors must survive edits.
 *
 * Comment anchors are stored as ProseMirror positions (from, to). When the
 * writer edits anywhere in the document, positions must remap so the anchor
 * still covers the same text. This is ProseMirror's `Mapping` mechanism —
 * the property the whole Review rail depends on (docs/fdd.md §7.1).
 */
import { describe, it, expect } from 'vitest';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';

const WORDS = Array.from({ length: 500 }, (_, i) => `word${i}`);
// Ten paragraphs of 50 words each = a realistic 500-word draft.
const paragraphs = Array.from({ length: 10 }, (_, p) =>
  `<p>${WORDS.slice(p * 50, (p + 1) * 50).join(' ')}</p>`
).join('');

function makeEditor() {
  return new Editor({
    extensions: [StarterKit],
    content: paragraphs,
  });
}

/** Find the absolute position range of a phrase in the doc. */
function findRange(editor: Editor, phrase: string): { from: number; to: number } {
  let result: { from: number; to: number } | null = null;
  editor.state.doc.descendants((node, pos) => {
    if (result || !node.isText || !node.text) return;
    const idx = node.text.indexOf(phrase);
    if (idx >= 0) result = { from: pos + idx, to: pos + idx + phrase.length };
  });
  if (!result) throw new Error(`phrase not found: ${phrase}`);
  return result;
}

function textAt(editor: Editor, from: number, to: number): string {
  return editor.state.doc.textBetween(from, to);
}

describe('anchor persistence through edits (TipTap/ProseMirror)', () => {
  it('anchor survives an insertion BEFORE it', () => {
    const editor = makeEditor();
    const anchor = findRange(editor, 'word300 word301 word302');

    // Insert a sentence near the top of the doc, well before the anchor.
    const insertAt = findRange(editor, 'word10').from;
    const tr = editor.state.tr.insertText('An inserted clause of some length. ', insertAt);
    const mapped = { from: tr.mapping.map(anchor.from), to: tr.mapping.map(anchor.to) };
    editor.view.dispatch(tr);

    expect(textAt(editor, mapped.from, mapped.to)).toBe('word300 word301 word302');
    expect(mapped.from).not.toBe(anchor.from); // it really did move
  });

  it('anchor survives a deletion BEFORE it', () => {
    const editor = makeEditor();
    const anchor = findRange(editor, 'word400 word401');

    const del = findRange(editor, 'word50 word51 word52 word53');
    const tr = editor.state.tr.delete(del.from, del.to);
    const mapped = { from: tr.mapping.map(anchor.from), to: tr.mapping.map(anchor.to) };
    editor.view.dispatch(tr);

    expect(textAt(editor, mapped.from, mapped.to)).toBe('word400 word401');
  });

  it('anchor survives edits AFTER it (positions unchanged)', () => {
    const editor = makeEditor();
    const anchor = findRange(editor, 'word100 word101');

    const insertAt = findRange(editor, 'word450').from;
    const tr = editor.state.tr.insertText('Trailing addition. ', insertAt);
    const mapped = { from: tr.mapping.map(anchor.from), to: tr.mapping.map(anchor.to) };
    editor.view.dispatch(tr);

    expect(mapped.from).toBe(anchor.from);
    expect(textAt(editor, mapped.from, mapped.to)).toBe('word100 word101');
  });

  it('anchor survives 25 successive scattered edits', () => {
    const editor = makeEditor();
    let anchor = findRange(editor, 'word250 word251 word252');

    for (let i = 0; i < 25; i++) {
      const targetWord = `word${(i * 19) % 200}`; // edits scattered before the anchor
      const at = findRange(editor, targetWord).from;
      const tr = i % 3 === 2
        ? editor.state.tr.delete(at, at + 4)
        : editor.state.tr.insertText(`x${i} `, at);
      anchor = { from: tr.mapping.map(anchor.from), to: tr.mapping.map(anchor.to) };
      editor.view.dispatch(tr);
    }

    expect(textAt(editor, anchor.from, anchor.to)).toBe('word250 word251 word252');
  });

  it('deletion ACROSS the anchor collapses it detectably (rebind case)', () => {
    const editor = makeEditor();
    const anchor = findRange(editor, 'word152 word153');

    // Delete a span that swallows the anchor entirely (same paragraph).
    const del = findRange(editor, 'word150 word151 word152 word153 word154');
    const tr = editor.state.tr.delete(del.from, del.to);
    const mappedFrom = tr.mapping.mapResult(anchor.from);
    const mappedTo = tr.mapping.mapResult(anchor.to);
    editor.view.dispatch(tr);

    // ProseMirror tells us the anchor content was deleted — the app can then
    // move the comment to "general notes" instead of pointing at wrong text.
    expect(mappedFrom.deleted || mappedTo.deleted).toBe(true);
  });

  it('markdown-style heading renders as a heading node (no raw #)', () => {
    const editor = new Editor({
      extensions: [StarterKit],
      content: '<h2>Epilogue</h2><p>Closing text.</p>',
    });
    const json = editor.getJSON();
    expect(json.content?.[0].type).toBe('heading');
    expect(editor.getText()).not.toContain('#');
  });
});
