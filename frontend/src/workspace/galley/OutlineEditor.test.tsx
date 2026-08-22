import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { OutlineEditor } from './OutlineEditor';
import * as api from '../api';

describe('OutlineEditor', () => {
  afterEach(() => vi.restoreAllMocks());

  test('loads and mounts the outline doc host (data-doc=outline) for a fresh project', async () => {
    vi.spyOn(api, 'getOutline').mockResolvedValue([]);
    render(<OutlineEditor projectId="p1" />);
    await waitFor(() =>
      expect(document.querySelector('[data-doc="outline"]')).toBeInTheDocument());
    // the BlockNote editor mounted (an empty seed bullet is present)
    await waitFor(() =>
      expect(document.querySelector('.gw-outline-item, .bn-editor')).toBeTruthy());
  });

  test('shows the loading skeleton before the load resolves', () => {
    vi.spyOn(api, 'getOutline').mockReturnValue(new Promise(() => {}));  // never resolves
    render(<OutlineEditor projectId="p1" />);
    expect(screen.getByTestId('bp-outline-loading')).toBeInTheDocument();
  });

  test('on a project switch it shows loading, never the previous project under the new id', async () => {
    // A resolves immediately; B never resolves (its load is still in flight).
    vi.spyOn(api, 'getOutline').mockImplementation((pid: string) =>
      pid === 'A' ? Promise.resolve([]) : new Promise(() => {}));
    const { rerender } = render(<OutlineEditor projectId="A" />);
    await waitFor(() =>
      expect(document.querySelector('.bp-outline-doc .bn-editor')).toBeTruthy());

    // Switch to B: the very next render must show the skeleton (the switch guard),
    // NOT project A's mounted board seeded under B's id.
    rerender(<OutlineEditor projectId="B" />);
    expect(screen.getByTestId('bp-outline-loading')).toBeInTheDocument();
    expect(document.querySelector('.bp-outline-doc .bn-editor')).toBeNull();
  });

  test('shows an error state with a retry when the load fails', async () => {
    vi.spyOn(api, 'getOutline').mockRejectedValue(new Error('boom'));
    render(<OutlineEditor projectId="p1" />);
    expect(await screen.findByRole('button', { name: /try again/i })).toBeInTheDocument();
    expect(screen.getByTestId('bp-outline-error')).toBeInTheDocument();
  });
});

import { toOutlineItems, nonOutlineBlockIds } from './outlineNormalize';

describe('outline block normalization (every line must be an outlineItem)', () => {
  test('toOutlineItems converts paragraph blocks to outlineItems, preserving content', () => {
    const loaded = [
      { id: 'a', type: 'paragraph', props: { textColor: 'red' },
        content: [{ type: 'text', text: 'Scene 1', styles: {} }], children: [] },
    ];
    const out = toOutlineItems(loaded as never) as unknown as Array<Record<string, unknown>>;
    expect(out[0].type).toBe('outlineItem');
    expect(out[0].content).toEqual(loaded[0].content);   // text kept
    expect(out[0].props).toBeUndefined();                // paragraph props dropped
  });

  test('toOutlineItems keeps an existing outlineItem status/collapsed and recurses children', () => {
    const loaded = [
      { id: 'p', type: 'outlineItem', props: { status: 'done', collapsed: true },
        content: [{ type: 'text', text: 'parent', styles: {} }],
        children: [{ id: 'c', type: 'paragraph', props: {},
          content: [{ type: 'text', text: 'child', styles: {} }], children: [] }] },
    ];
    const out = toOutlineItems(loaded as never) as unknown as Array<Record<string, unknown>>;
    expect(out[0].props).toEqual({ status: 'done', collapsed: true });
    const kids = out[0].children as Array<Record<string, unknown>>;
    expect(kids[0].type).toBe('outlineItem');            // nested paragraph healed too
  });

  test('nonOutlineBlockIds finds stray blocks recursively (drives the onChange heal)', () => {
    const doc = [
      { id: 'a', type: 'outlineItem', children: [
        { id: 'b', type: 'paragraph', children: [] },
      ] },
      { id: 'c', type: 'paragraph', children: [] },
    ];
    expect(nonOutlineBlockIds(doc as never).sort()).toEqual(['b', 'c']);
  });
});
