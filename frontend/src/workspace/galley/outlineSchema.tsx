/* eslint-disable react-refresh/only-export-components -- a schema/registry
   module (BlockNote block spec + status helpers), not a component file; the
   block's render happens to return JSX. */
/**
 * outlineSchema (GW 3.8) — the BlockNote schema for the free-form outliner.
 *
 * A single custom block, `outlineItem`: a WorkFlowy-style bullet with inline text,
 * a per-line status chip (New → Draft → Completed), and — when it has children — a
 * collapse toggle. Nesting (Tab / Shift+Tab), drag-reorder, Enter-siblings and
 * collapse all ride BlockNote's built-in block tree; this block only adds the chip
 * and the two custom props (`status`, `collapsed`).
 *
 * SELECT-TO-QUOTE CONTRACT (spec §5.1): the block's DOM wrapper carries
 * `data-pid={block.id}`. The Outline tab's `<article data-doc="outline">` ancestor
 * supplies the doc key, so `useTextSelection.hostFor` resolves a selection inside a
 * line to `{ doc: 'outline', pid: block.id }` with NO change to that hook. The chip
 * and gutter are `contentEditable={false}` and OUTSIDE the `contentRef` span, so a
 * select-drag over the text is never hijacked into a control and the quoted text is
 * exactly the line's prose.
 *
 * License discipline: only `@blocknote/core` + `@blocknote/react` (MPL-2.0). NEVER
 * import `@blocknote/xl-*` (commercial).
 */
import { useContext, useState } from 'react';
import { BlockNoteSchema, defaultBlockSpecs } from '@blocknote/core';
import { createReactBlockSpec } from '@blocknote/react';
import { OutlineNumberContext } from './outlineNumbering';

/** The three outline statuses, in cycle order. */
export const OUTLINE_STATUSES = ['new', 'draft', 'done'] as const;
export type OutlineStatus = (typeof OUTLINE_STATUSES)[number];

/** The human label carries the meaning (aria + title) — colour is redundant
 *  reinforcement (Okabe-Ito via `[data-status]` CSS), so the chip is CVD-safe. */
export const STATUS_LABEL: Readonly<Record<OutlineStatus, string>> = {
  new: 'New',
  draft: 'Draft',
  done: 'Completed',
};

export function nextStatus(s: OutlineStatus): OutlineStatus {
  return OUTLINE_STATUSES[(OUTLINE_STATUSES.indexOf(s) + 1) % OUTLINE_STATUSES.length];
}

/** The custom `outlineItem` block: inline content + status/collapsed props. */
const outlineItemSpec = createReactBlockSpec(
  {
    type: 'outlineItem',
    content: 'inline',
    propSchema: {
      status: { default: 'new', values: [...OUTLINE_STATUSES] },
      collapsed: { default: false },
    },
  },
  {
    render: ({ block, editor, contentRef }) => {
      const status = (block.props.status ?? 'new') as OutlineStatus;
      const collapsed = Boolean(block.props.collapsed);
      const hasChildren = (block.children?.length ?? 0) > 0;
      // Hierarchical number (UAT #2), computed from the live tree by OutlineBoard.
      // eslint-disable-next-line react-hooks/rules-of-hooks -- render() IS the block's React component body
      const number = useContext(OutlineNumberContext).get(block.id) ?? '';
      // Delete-with-children is a two-click confirm (review fix): a single misclick
      // must not silently discard a whole sub-outline. Leaf lines delete on one click.
      // eslint-disable-next-line react-hooks/rules-of-hooks -- render() IS the block's React component body
      const [confirmingDelete, setConfirmingDelete] = useState(false);

      const onDelete = (): void => {
        if (hasChildren && !confirmingDelete) {
          setConfirmingDelete(true);
          return;
        }
        // The root blockGroup must stay non-empty (BlockNote rejects an empty doc):
        // deleting the SOLE top-level line replaces it with a fresh empty line so the
        // editor never enters an invalid empty state.
        const soleTopLevel =
          editor.document.length === 1 && editor.document[0]?.id === block.id;
        if (soleTopLevel) {
          editor.replaceBlocks([block], [{ type: 'outlineItem' }]);
        } else {
          editor.removeBlocks([block]);
        }
      };

      return (
        <div
          className="gw-outline-item"
          data-pid={block.id}
          data-status={status}
          data-collapsed={collapsed ? 'true' : 'false'}
        >
          {/* Non-editable gutter: collapse toggle + bullet. Kept OUT of the
              contentRef span so a text selection is never hijacked. */}
          <div className="gw-outline-gutter" contentEditable={false}>
            {hasChildren ? (
              <button
                type="button"
                className="gw-outline-collapse"
                aria-label={collapsed ? 'Expand' : 'Collapse'}
                aria-expanded={!collapsed}
                onClick={() =>
                  editor.updateBlock(block, { props: { collapsed: !collapsed } })
                }
              >
                <span className="gw-outline-collapse-glyph" aria-hidden="true">▾</span>
              </button>
            ) : (
              <span className="gw-outline-collapse-spacer" aria-hidden="true" />
            )}
            <span className="gw-outline-number" aria-hidden="true">{number}</span>
          </div>

          {/* The editable line — the quotable surface. */}
          <span className="gw-outline-text" ref={contentRef} />

          {/* Trailing status chip — after the text so it reads as a line tag,
              not gutter clutter. Non-editable so a click never enters the text. */}
          <button
            type="button"
            className="gw-outline-chip"
            contentEditable={false}
            title={STATUS_LABEL[status]}
            aria-label={`Status: ${STATUS_LABEL[status]}. Click to change.`}
            onClick={() =>
              editor.updateBlock(block, { props: { status: nextStatus(status) } })
            }
          >
            {STATUS_LABEL[status]}
          </button>

          {/* Trailing trash (UAT #5): delete this line directly, no drag menu.
              Non-editable so a click never enters the text. */}
          <button
            type="button"
            className={`gw-outline-delete${confirmingDelete ? ' gw-outline-delete-armed' : ''}`}
            contentEditable={false}
            title={confirmingDelete ? 'Click again to delete this line and its nested lines' : 'Delete line'}
            aria-label={
              confirmingDelete
                ? 'Confirm delete of this line and its nested lines'
                : 'Delete this line'
            }
            onClick={onDelete}
            onBlur={() => setConfirmingDelete(false)}
          >
            <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true" focusable="false">
              <path
                d="M2.8 3.6h10.4M6 3.6V2.3c0-.4.3-.7.7-.7h2.6c.4 0 .7.3.7.7v1.3M4.4 3.6l.6 9.2c0 .5.4.9.9.9h4.2c.5 0 .9-.4.9-.9l.6-9.2"
                fill="none" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"
              />
            </svg>
          </button>
        </div>
      );
    },
  },
);

/** The outline editor's schema: the default blocks plus our `outlineItem`. */
export const outlineSchema = BlockNoteSchema.create({
  blockSpecs: {
    ...defaultBlockSpecs,
    outlineItem: outlineItemSpec(),
  },
});
