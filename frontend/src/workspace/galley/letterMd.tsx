/**
 * letterMd (GW3 Phase 1, post-review Group F) — the editor's-letter markdown
 * renderer, extracted so LetterDoc AND Phase 3's letter card share ONE honest
 * renderer instead of drifting copies.
 *
 * Deliberately minimal + SAFE: inline **bold** / *italic* become React nodes
 * (never raw HTML), `#`-headings become real heading elements. The letter must
 * READ like a letter, not show its own markup.
 */
import type { ReactNode } from 'react';

/** A parsed letter block: a heading (levels map to h4–h6) or a paragraph. */
export interface LetterBlock {
  kind: 'heading' | 'para';
  level?: 'h4' | 'h5' | 'h6';
  text: string;
}

/** Inline emphasis → real strong/em nodes; everything else stays plain text. */
export function inline(text: string): ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g);
  return parts.map((part, i) => {
    if (/^\*\*[^*]+\*\*$/.test(part)) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (/^\*[^*]+\*$/.test(part)) return <em key={i}>{part.slice(1, -1)}</em>;
    return part;
  });
}

/**
 * Split `letter_md` into heading/paragraph blocks (no md lib).
 *
 * PER-LINE handling (the fix): blocks are split on BLANK lines, and WITHIN a
 * block only the FIRST line is tested for a `#{1,3} ` heading. A block like
 * "## The overall read\nYou have bones here." becomes a heading PLUS a
 * paragraph — the earlier `\s+ → space` collapse merged the two, folding the
 * prose into the heading. Blocks with no leading heading stay a single
 * paragraph (internal newlines collapse to spaces, as prose reflows).
 */
export function toBlocks(md: string): LetterBlock[] {
  const blocks: LetterBlock[] = [];
  for (const raw of md.split(/\n{2,}/)) {
    const block = raw.replace(/\r\n?/g, '\n').trim();
    if (!block) continue;
    const lines = block.split('\n');
    const heading = /^(#{1,3})\s+(.*)$/.exec(lines[0].trim());
    if (heading) {
      const level = `h${Math.min(heading[1].length + 3, 6)}` as 'h4' | 'h5' | 'h6';
      blocks.push({ kind: 'heading', level, text: heading[2].trim() });
      // Any prose that shared the heading's block is its own paragraph.
      const rest = lines.slice(1).join(' ').replace(/\s+/g, ' ').trim();
      if (rest) blocks.push({ kind: 'para', text: rest });
    } else {
      blocks.push({ kind: 'para', text: block.replace(/\s+/g, ' ').trim() });
    }
  }
  return blocks;
}

/**
 * Render parsed blocks as the letter's prose. Each block carries a stable
 * `data-pid` (qualified by the review id so a persisted citation can't silently
 * point at a different review's letter) + `data-doc="letter"` for the selection
 * hook, and keeps the `.bp-letter-h` / `.bp-letter-open` classes.
 *
 * A plain render function (not a `Capitalized` component) so this module can
 * co-export `inline` / `toBlocks` without tripping react-refresh's
 * only-export-components rule. LetterDoc + Phase 3's letter card call it as
 * `{renderLetterBlocks(blocks, reviewId)}`.
 */
export function renderLetterBlocks(blocks: LetterBlock[], reviewId: string): ReactNode {
  return blocks.map((block, i) => {
    const pid = `lt-${reviewId}-open-${i}`;
    if (block.kind === 'heading') {
      const Tag = block.level ?? 'h4';
      return (
        <Tag key={i} className="bp-letter-h" data-pid={pid} data-doc="letter">
          {inline(block.text)}
        </Tag>
      );
    }
    return (
      <p key={i} className="bp-letter-open" data-pid={pid} data-doc="letter">
        {inline(block.text)}
      </p>
    );
  });
}
