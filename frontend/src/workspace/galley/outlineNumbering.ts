/**
 * outlineNumbering (GW 3.8 R2, UAT #2) — hierarchical numbers for the outliner.
 *
 * BlockNote has no native multilevel-numbered mode for a custom block type, so we
 * derive the number strings ourselves by walking the live block tree: each
 * `outlineItem` gets `<parent>.<1-based sibling index>` — `1`, `1.1`, `1.2.1`.
 * The map is recomputed on every STRUCTURE change and handed to the block render
 * via context, so add / delete / indent / outdent / drag-reorder all stay correct.
 *
 * Non-`outlineItem` blocks are transparent to numbering (they take no index and
 * pass their prefix through) — a defensive guard; `outlineNormalize` keeps every
 * line an `outlineItem` in practice.
 */
import { createContext } from 'react';

/** The minimal shape we read off a BlockNote block (id + type + children). */
export interface NumberedBlock {
  id: string;
  type: string;
  children?: NumberedBlock[];
}

/** Walk the tree and map every `outlineItem` block id → its hierarchical number. */
export function buildOutlineNumbers(blocks: readonly NumberedBlock[]): Map<string, string> {
  const out = new Map<string, string>();
  const walk = (nodes: readonly NumberedBlock[], prefix: string): void => {
    let idx = 0;
    for (const b of nodes) {
      if (b.type === 'outlineItem') {
        idx += 1;
        const num = prefix ? `${prefix}.${idx}` : `${idx}`;
        out.set(b.id, num);
        if (b.children && b.children.length) walk(b.children, num);
      } else if (b.children && b.children.length) {
        // A stray non-outline block is invisible to numbering: no index, same prefix.
        walk(b.children, prefix);
      }
    }
  };
  walk(blocks, '');
  return out;
}

/** Structural equality of two id→number maps (skip a re-render when nothing moved). */
export function numbersEqual(a: Map<string, string>, b: Map<string, string>): boolean {
  if (a === b) return true;
  if (a.size !== b.size) return false;
  for (const [k, v] of a) {
    if (b.get(k) !== v) return false;
  }
  return true;
}

/** Block id → hierarchical number, supplied by OutlineBoard, read by the block render. */
export const OutlineNumberContext = createContext<Map<string, string>>(new Map());
