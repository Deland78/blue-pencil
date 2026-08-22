/**
 * Anchor decorations + re-verification policy (Phase 2, Task 7).
 *
 * A review's anchored issues bind to a block by its stable `blockId` and a
 * character span [start, end) into that block's text (see backend
 * app/models/review.py IssueAnchor). The manuscript keeps being edited after a
 * review runs, so before we highlight anything we RE-VERIFY the stored span
 * still points at the text the note was written about — never highlight the
 * wrong words.
 *
 * The policy, per issue, at compute time:
 *   1. Find the block whose `blockId` attr matches the anchor.
 *   2. If `text.slice(start, end) === matched_text` → decorate there.
 *   3. Else if `text.indexOf(matched_text)` finds it → decorate at the found
 *      offsets (survives edits *before* the span, which shift it).
 *   4. Else → no decoration, and the issue is reported as stale so the rail
 *      (Task 8) can tell the writer the text this note referred to has changed.
 *
 * This is a PURE function of (issues, editorState). Recompute is caller-driven
 * (Task 8 debounces it with the autosave cadence); there is no plugin state.
 */
import { Decoration, DecorationSet } from '@tiptap/pm/view';
import type { EditorState } from '@tiptap/pm/state';
import type { Node as PMNode } from '@tiptap/pm/model';
import type { Issue, IssueSeverity } from './api';

/** Severity → the CSS class the manuscript renders that anchor with. */
const SEVERITY_CLASS: Record<IssueSeverity, string> = {
  must: 'bp-anchor-must',
  should: 'bp-anchor-should',
  could: 'bp-anchor-could',
  strength: 'bp-anchor-strength',
};

export interface AnchorDecorations {
  /** Inline decorations for every issue whose anchor re-verified. */
  decorations: DecorationSet;
  /** Ids of anchored issues whose text has changed — decorate nothing. */
  staleIssueIds: string[];
}

/** Map each top-level block's stable id to its node + document position. */
function indexBlocks(doc: PMNode): Map<string, { node: PMNode; pos: number }> {
  const byId = new Map<string, { node: PMNode; pos: number }>();
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true; // descend into structure, not text
    const blockId = node.attrs?.blockId;
    if (typeof blockId === 'string' && blockId && !byId.has(blockId)) {
      byId.set(blockId, { node, pos });
    }
    return false; // a textblock's inline children never carry a blockId
  });
  return byId;
}

/**
 * Build the anchor decoration set for `issues` against the current editor
 * `state`, re-verifying each anchor and collecting the stale ones.
 */
export function computeAnchorDecorations(
  issues: Issue[],
  state: EditorState,
): AnchorDecorations {
  const doc = state.doc;
  const byId = indexBlocks(doc);
  const decorations: Decoration[] = [];
  const staleIssueIds: string[] = [];

  for (const issue of issues) {
    const anchor = issue.anchor;
    if (!anchor) continue; // only anchored issues decorate the manuscript

    const entry = byId.get(anchor.block_id);
    if (!entry) {
      staleIssueIds.push(issue.id); // the block was deleted
      continue;
    }

    const text = entry.node.textContent;
    let start = anchor.start;
    let end = anchor.end;

    if (anchor.matched_text.length > 0 && text.slice(anchor.start, anchor.end) === anchor.matched_text) {
      // Stored offsets still hold. Clamp `end` to the verified match length —
      // never trust a stored end that runs past the text we actually matched
      // (a zero-length match, guarded above, would also decorate nothing).
      end = start + anchor.matched_text.length;
    } else if (anchor.matched_text.length > 0 && text.indexOf(anchor.matched_text) !== -1) {
      // Text shifted (an edit before the span): re-anchor at the found offsets.
      start = text.indexOf(anchor.matched_text);
      end = start + anchor.matched_text.length;
    } else {
      // The matched text itself changed (or vanished) — never guess.
      staleIssueIds.push(issue.id);
      continue;
    }

    // Block content starts one position after the node's own position.
    const contentStart = entry.pos + 1;
    const cls = SEVERITY_CLASS[issue.severity] ?? SEVERITY_CLASS.could;
    decorations.push(
      Decoration.inline(
        contentStart + start,
        contentStart + end,
        { class: cls },
        // Spec carries the issue id + severity so Task 8 can map a decoration
        // back to its issue (and tests can assert without touching internals).
        { issueId: issue.id, severity: issue.severity, class: cls },
      ),
    );
  }

  return { decorations: DecorationSet.create(doc, decorations), staleIssueIds };
}
