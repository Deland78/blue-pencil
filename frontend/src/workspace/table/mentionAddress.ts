import type { TableAddressed } from '../api';

export interface ParsedMention {
  /** The persona a leading @mention addressed, or null when there is none. */
  addressed: TableAddressed | null;
  /** The message with any leading @mention token removed. */
  text: string;
}

// A leading @editor / @writer / @both (case-insensitive) is an address ONLY when
// the handle is a STANDALONE token — the char after it must be end-of-string,
// whitespace, a separator (`, : ; ! ?`), or a SENTENCE dot (a `.` that ends the
// token: followed by whitespace or end-of-string). All of this is a zero-width
// lookahead; nothing is consumed here.
//
// The `\.(?:\s|$)` alternative is what lets a sentence dot terminate the address
// ("@Editor. Tighten this." and a bare "@Editor.") while a dot glued to a word
// char stays prose — "@editor.com" is a domain, NOT an address. An apostrophe,
// hyphen, or any other word char also means prose, so "@Writer's block",
// "@Writer-led", and "@editornaut" all pass through untouched.
//
// The old `\b[\s,:.!?-]*` tail is gone: `\b` treated `'`/`-` as boundaries and
// mis-routed those. Any leading `[\s,:;!?.]` separator is stripped from the body
// below, preserving the 3.1 comma/colon/bang/question/dot grammar
// ("@Editor, tighten" → "tighten", "@Editor! think" → "think").
// Accepted limitation: "@both sides" still routes to Both (space follows "both").
const MENTION_RE = /^@(editor|writer|both)(?=$|[\s,:;!?]|\.(?:\s|$))/i;

/**
 * Parse a leading `@Editor` / `@Writer` / `@Both` handle so a composer message
 * can be routed to a single persona via the existing `addressed` field
 * (GW3.1 #3). No recognized handle → the text is returned unchanged with
 * `addressed: null`, so ordinary messages (and stray `@`s) are untouched.
 */
export function parseMention(raw: string): ParsedMention {
  const match = raw.match(MENTION_RE);
  if (!match) return { addressed: null, text: raw };
  return {
    addressed: match[1].toLowerCase() as TableAddressed,
    // The lookahead consumed nothing past the handle, so strip any leading
    // separator that followed it — whitespace, `, : ; ! ?`, or a sentence dot
    // (e.g. "@Editor, x" → "x", "@Editor. Tighten this." → "Tighten this.").
    text: raw.slice(match[0].length).replace(/^[\s,:;!?.]+/, ''),
  };
}
