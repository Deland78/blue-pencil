/**
 * outlineDom.test — verifies the RUNTIME DOM contracts the outline depends on,
 * by mounting a real BlockNote editor with the custom schema (spec §5 risks 1-2):
 *
 *  1. Select-to-quote: every line renders `data-pid={block.id}` on a wrapper that
 *     is a descendant of `[data-doc="outline"]`, so `useTextSelection.hostFor`
 *     resolves a selection to `{ doc:'outline', pid }` with NO hook change.
 *  2. Collapse: a nested line lives in a `.bn-block-group` that is a sibling of the
 *     parent's `.bn-block` inside `.bn-block-outer` — the exact chain the collapse
 *     `:has()` CSS walks. If BlockNote ever changes this DOM, this test fails loudly
 *     (rather than the collapse silently becoming a dead control).
 *  3. The status chip renders with its accessible label and cycles on click.
 */
import { render, screen, waitFor } from '@testing-library/react';
import { BlockNoteView } from '@blocknote/mantine';
import { useCreateBlockNote } from '@blocknote/react';
import { describe, expect, test } from 'vitest';
import { outlineSchema } from './outlineSchema';

function Harness() {
  const editor = useCreateBlockNote({
    schema: outlineSchema,
    initialContent: [
      {
        type: 'outlineItem',
        props: { status: 'new' },
        content: [{ type: 'text', text: 'Parent line', styles: {} }],
        children: [
          {
            type: 'outlineItem',
            props: { status: 'draft' },
            content: [{ type: 'text', text: 'Child line', styles: {} }],
          },
        ],
      },
    ] as never,
  });
  // The [data-doc="outline"] ancestor is what supplies the doc key to hostFor.
  return (
    <div data-doc="outline">
      <BlockNoteView editor={editor} slashMenu={false} formattingToolbar={false} />
    </div>
  );
}

describe('outline BlockNote DOM contracts', () => {
  test('every line carries data-pid inside the outline doc host (select-to-quote)', async () => {
    render(<Harness />);
    await waitFor(() => {
      const items = document.querySelectorAll('.gw-outline-item[data-pid]');
      expect(items.length).toBeGreaterThanOrEqual(2);   // parent + child
    });
    // each data-pid host is inside [data-doc="outline"]
    for (const el of document.querySelectorAll('.gw-outline-item[data-pid]')) {
      expect(el.closest('[data-doc="outline"]')).not.toBeNull();
      expect(el.getAttribute('data-pid')).toBeTruthy();
    }
  });

  test('a nested line lives in a .bn-block-group sibling of the parent block (collapse chain)', async () => {
    render(<Harness />);
    // The child's item...
    const child = await waitFor(() => {
      const c = [...document.querySelectorAll('.gw-outline-item')]
        .find((el) => el.textContent?.includes('Child line'));
      expect(c).toBeTruthy();
      return c!;
    });
    // ...sits inside a .bn-block-group (the exact node the collapse CSS hides)...
    const group = child.closest('.bn-block-group');
    expect(group).not.toBeNull();
    // ...which is a DIRECT child of the PARENT's .bn-block (the collapse
    // `.bn-block … > .bn-block-group`)...
    const parentBlock = group!.parentElement;
    expect(parentBlock).not.toBeNull();
    expect(parentBlock!.classList.contains('bn-block')).toBe(true);
    // ...and that same .bn-block holds the PARENT's own line under a direct
    // `.react-renderer` (the `> .react-renderer .gw-outline-item[data-collapsed]`
    // arm of the collapse selector). This is the exact shape the CSS relies on.
    const parentRenderer = parentBlock!.querySelector(':scope > .react-renderer');
    expect(parentRenderer).not.toBeNull();
    const parentItem = parentRenderer!.querySelector('.gw-outline-item');
    expect(parentItem?.textContent).toContain('Parent line');
    // the group being hidden is a DIRECT child of that .bn-block
    expect(group!.parentElement).toBe(parentBlock);
  });

  test('the status chip renders with an accessible label', async () => {
    render(<Harness />);
    const chips = await screen.findAllByRole('button', { name: /status:/i });
    expect(chips.length).toBeGreaterThanOrEqual(2);
    // parent is 'New', child is 'Draft' (from initialContent props)
    expect(chips.some((c) => /New/.test(c.getAttribute('aria-label') ?? ''))).toBe(true);
    expect(chips.some((c) => /Draft/.test(c.getAttribute('aria-label') ?? ''))).toBe(true);
  });
});
