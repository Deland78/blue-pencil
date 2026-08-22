import { describe, it, expect, afterEach } from 'vitest';
import { Editor } from '@tiptap/core';
import { manuscriptExtensions, blocksToTiptapDoc, type Block } from '../blocks';
import {
  searchPlugin,
  searchPluginKey,
  computeDocMatches,
  readSearchCount,
  currentMatch,
  activeQuery,
  SEARCH_MATCH_CAP,
  type SearchQuery,
} from './searchPlugin';

let editors: Editor[] = [];

afterEach(() => {
  for (const e of editors) e.destroy();
  editors = [];
});

function makeEditor(blocks: Block[]): Editor {
  const el = document.createElement('div');
  document.body.appendChild(el);
  const editor = new Editor({
    element: el,
    extensions: manuscriptExtensions(),
    content: blocksToTiptapDoc(blocks),
  });
  editor.registerPlugin(searchPlugin());
  editors.push(editor);
  return editor;
}

const q = (query: string, over: Partial<SearchQuery> = {}): SearchQuery => ({
  query,
  caseSensitive: false,
  wholeWord: false,
  ...over,
});

function setQuery(editor: Editor, query: SearchQuery | null) {
  const tr = editor.state.tr;
  tr.setMeta(searchPluginKey, { kind: 'set', query });
  tr.setMeta('addToHistory', false);
  editor.view.dispatch(tr);
}

function step(editor: Editor, dir: 1 | -1) {
  const tr = editor.state.tr;
  tr.setMeta(searchPluginKey, { kind: 'step', dir });
  tr.setMeta('addToHistory', false);
  editor.view.dispatch(tr);
}

/** Replace the active match, carrying the `replaced` advance meta (as the editor does). */
function replaceCurrent(editor: Editor, replacement: string) {
  const m = currentMatch(editor.state);
  if (!m) return;
  const tr = editor.state.tr.insertText(replacement, m.from, m.to);
  tr.setMeta(searchPluginKey, { kind: 'replaced', at: m.from + replacement.length });
  editor.view.dispatch(tr);
}

const p = (id: string, text: string): Block => ({ id, type: 'paragraph', origin: 'writer', text });

describe('computeDocMatches', () => {
  it('finds matches across blocks and reports uncapped total', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'the cat sat'), p('bbbbbbbbbbbb', 'the cat ran')]);
    const { matches, total } = computeDocMatches(editor.state.doc, q('cat'));
    expect(total).toBe(2);
    expect(matches).toHaveLength(2);
    // Positions are real PM positions inside the second block, past the first.
    expect(matches[1].from).toBeGreaterThan(matches[0].from);
  });

  it('caps the decorated matches but keeps the true total', () => {
    const many = Array.from({ length: 350 }, () => 'x').join(' ');
    const editor = makeEditor([p('aaaaaaaaaaaa', many)]);
    const { matches, total } = computeDocMatches(editor.state.doc, q('x'));
    expect(total).toBe(350);
    expect(matches).toHaveLength(SEARCH_MATCH_CAP);
  });
});

describe('searchPlugin', () => {
  it('decorates every match with a distinct current class', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'cat cat cat')]);
    setQuery(editor, q('cat'));
    const all = editor.view.dom.querySelectorAll('.bp-search-match');
    expect(all).toHaveLength(3);
    const current = editor.view.dom.querySelectorAll('.bp-search-current');
    expect(current).toHaveLength(1);
    expect(readSearchCount(editor.state)).toEqual({ current: 1, total: 3, capped: false });
  });

  it('reports the ">cap" state honestly', () => {
    const many = Array.from({ length: 305 }, () => 'x').join(' ');
    const editor = makeEditor([p('aaaaaaaaaaaa', many)]);
    setQuery(editor, q('x'));
    const count = readSearchCount(editor.state);
    expect(count.total).toBe(305);
    expect(count.capped).toBe(true);
    expect(editor.view.dom.querySelectorAll('.bp-search-match')).toHaveLength(SEARCH_MATCH_CAP);
  });

  it('next/prev wrap the current match', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'cat cat cat')]);
    setQuery(editor, q('cat'));
    expect(readSearchCount(editor.state).current).toBe(1);
    step(editor, 1);
    expect(readSearchCount(editor.state).current).toBe(2);
    step(editor, 1);
    expect(readSearchCount(editor.state).current).toBe(3);
    step(editor, 1); // wraps
    expect(readSearchCount(editor.state).current).toBe(1);
    step(editor, -1); // wraps back
    expect(readSearchCount(editor.state).current).toBe(3);
  });

  it('clearing the query removes all decorations', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'cat cat')]);
    setQuery(editor, q('cat'));
    expect(editor.view.dom.querySelectorAll('.bp-search-match')).toHaveLength(2);
    setQuery(editor, null);
    expect(editor.view.dom.querySelectorAll('.bp-search-match')).toHaveLength(0);
    expect(activeQuery(editor.state)).toBeNull();
    expect(readSearchCount(editor.state)).toEqual({ current: 0, total: 0, capped: false });
  });

  it('re-scans as the writer edits under an active query', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'cat')]);
    setQuery(editor, q('cat'));
    expect(readSearchCount(editor.state).total).toBe(1);
    // Type another "cat" at the end of the doc.
    const end = editor.state.doc.content.size - 1;
    editor.view.dispatch(editor.state.tr.insertText(' cat', end));
    expect(readSearchCount(editor.state).total).toBe(2);
  });

  it('exposes the active match range for replace', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'cat cat')]);
    setQuery(editor, q('cat'));
    const m = currentMatch(editor.state);
    expect(m).not.toBeNull();
    expect(editor.state.doc.textBetween(m!.from, m!.to)).toBe('cat');
  });

  it('G1: replace advances past the replacement — "cat cat" → "cats cats", never "catss"', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'cat cat')]);
    setQuery(editor, q('cat'));
    replaceCurrent(editor, 'cats'); // first cat → cats, active must move to the 2nd
    expect(editor.state.doc.textContent).toBe('cats cat');
    expect(readSearchCount(editor.state).current).toBe(2);
    replaceCurrent(editor, 'cats'); // second cat → cats
    // The non-advancing bug would re-land on the "cat" inside "cats" and produce
    // "catss cat"; advancing yields both words replaced exactly once.
    expect(editor.state.doc.textContent).toBe('cats cats');
  });

  it('G1: a case-only replacement still advances (alice→Alice: 1 → 2)', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'alice and alice')]);
    setQuery(editor, q('alice')); // case-insensitive: "Alice" still matches
    expect(readSearchCount(editor.state).current).toBe(1);
    replaceCurrent(editor, 'Alice');
    expect(editor.state.doc.textContent).toBe('Alice and alice');
    expect(readSearchCount(editor.state).current).toBe(2);
  });

  it('G2: typing an EARLIER occurrence keeps the active match on the same textual one', () => {
    const editor = makeEditor([p('aaaaaaaaaaaa', 'cat cat')]);
    setQuery(editor, q('cat'));
    step(editor, 1); // current = 2 (the second cat)
    const before = currentMatch(editor.state)!;
    // Insert a NEW "cat " at the very start — an earlier occurrence.
    editor.view.dispatch(editor.state.tr.insertText('cat ', 1));
    // 3 matches now; the active one must be the SAME occurrence the writer was
    // on (now the 3rd), not a bare index 2 that points at a different word.
    expect(readSearchCount(editor.state)).toMatchObject({ current: 3, total: 3 });
    expect(currentMatch(editor.state)!.from).toBe(before.from + 4);
  });
});
