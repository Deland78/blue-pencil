/**
 * outlineNormalize (GW 3.8) — keep every outline line an `outlineItem`.
 *
 * BlockNote creates a `paragraph` block on Enter and as the empty-doc fallback, and
 * a stored outline may hold legacy paragraphs. A paragraph has no status chip, no
 * bullet, and no `data-pid` (so no collapse and no select-to-quote). These helpers
 * heal that: `toOutlineItems` coerces loaded content at editor creation (no cursor
 * disruption); `nonOutlineBlockIds` drives the per-change conversion of any stray
 * block the editor produces afterward.
 */
import type { OutlineBlock } from '../api';
import { outlineSchema } from './outlineSchema';

/** A partial block typed against OUR schema (so `outlineItem` is a valid type). */
export type OutlinePartialBlock = typeof outlineSchema.PartialBlock;

/** Coerce loaded blocks so EVERY line is an `outlineItem` (recursively). Paragraph
 *  props (textColor/…) are dropped; outlineItem props (status/collapsed) are carried
 *  when already present so a healed line keeps its status. */
export function toOutlineItems(blocks: OutlineBlock[]): OutlinePartialBlock[] {
  return blocks.map((b) => {
    const src = b as {
      props?: Record<string, unknown>;
      content?: unknown;
      children?: OutlineBlock[];
    };
    const props =
      src.props && 'status' in src.props
        ? { status: src.props.status, collapsed: src.props.collapsed ?? false }
        : undefined;
    return {
      type: 'outlineItem',
      ...(props ? { props } : {}),
      ...(src.content !== undefined ? { content: src.content } : {}),
      ...(src.children?.length ? { children: toOutlineItems(src.children) } : {}),
    } as OutlinePartialBlock;
  });
}

/** Collect the ids of every block (at any depth) that is NOT an outlineItem. */
export function nonOutlineBlockIds(
  blocks: { id: string; type: string; children?: unknown[] }[],
): string[] {
  const strays: string[] = [];
  const walk = (list: typeof blocks) => {
    for (const b of list) {
      if (b.type !== 'outlineItem') strays.push(b.id);
      if (Array.isArray(b.children) && b.children.length) {
        walk(b.children as typeof blocks);
      }
    }
  };
  walk(blocks);
  return strays;
}
