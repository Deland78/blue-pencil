import { describe, expect, it } from 'vitest';

import { parseMention } from './mentionAddress';

// A leading @Editor/@Writer/@Both routes the turn to that persona via the
// existing `addressed` field, stripping the token from the sent text (GW3.1 #3).
describe('parseMention', () => {
  it('routes @Editor to the editor and strips the token', () => {
    expect(parseMention('@Editor tighten this')).toEqual({ addressed: 'editor', text: 'tighten this' });
  });

  it('is case- and punctuation-insensitive', () => {
    expect(parseMention('@writer, give me a darker take')).toEqual({
      addressed: 'writer',
      text: 'give me a darker take',
    });
    expect(parseMention('@BOTH weigh in')).toEqual({ addressed: 'both', text: 'weigh in' });
  });

  it('passes through when there is no leading mention', () => {
    expect(parseMention('what do you think, editor?')).toEqual({
      addressed: null,
      text: 'what do you think, editor?',
    });
  });

  it('ignores a bare @ or an unknown handle', () => {
    expect(parseMention('@ hello')).toEqual({ addressed: null, text: '@ hello' });
    expect(parseMention('@bob look here')).toEqual({ addressed: null, text: '@bob look here' });
    expect(parseMention('@editornaut is not editor')).toEqual({
      addressed: null,
      text: '@editornaut is not editor',
    });
  });

  it("does not treat @Writer's as an address — handle must be a standalone token", () => {
    expect(parseMention("@Writer's block is real")).toEqual({ addressed: null, text: "@Writer's block is real" });
  });

  it('a standalone handle still routes, with the leading space stripped', () => {
    expect(parseMention('@Writer tighten this')).toEqual({ addressed: 'writer', text: 'tighten this' });
    expect(parseMention('@Both x')).toEqual({ addressed: 'both', text: 'x' });
    expect(parseMention('@editor')).toEqual({ addressed: 'editor', text: '' });
    expect(parseMention('@editornaut hi')).toEqual({ addressed: null, text: '@editornaut hi' });
  });

  it('comma/colon after the handle still address (3.1 grammar preserved — Fable ruling)', () => {
    expect(parseMention('@Editor, tighten this')).toEqual({ addressed: 'editor', text: 'tighten this' });
    expect(parseMention('@editor: now the ending')).toEqual({ addressed: 'editor', text: 'now the ending' });
  });

  it('hyphenated prose is not an address', () => {
    expect(parseMention('@Writer-led plans work')).toEqual({ addressed: null, text: '@Writer-led plans work' });
  });

  it('a sentence-ending dot terminates the address (but not @editor.com)', () => {
    // A dot followed by whitespace or end-of-string is a sentence dot — the
    // handle is still a standalone token, so it routes (F3 regression: 3.1
    // routed these; the lookahead-tightening dropped them into the prose).
    expect(parseMention('@Editor. Tighten this.')).toEqual({ addressed: 'editor', text: 'Tighten this.' });
    expect(parseMention('@Editor.')).toEqual({ addressed: 'editor', text: '' });
    // But a dot glued to a word char (a domain) stays prose — NOT an address.
    expect(parseMention('@editor.com is my address')).toEqual({
      addressed: null,
      text: '@editor.com is my address',
    });
  });

  it('bang/question after the handle still address (widened terminators)', () => {
    expect(parseMention('@Editor! what do you think')).toEqual({ addressed: 'editor', text: 'what do you think' });
    expect(parseMention('@writer? help')).toEqual({ addressed: 'writer', text: 'help' });
  });
});
