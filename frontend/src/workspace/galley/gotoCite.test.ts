import { describe, it, expect, vi, beforeEach } from 'vitest';

import { runGotoCite, scrollGalleyRef, flashElement, cssEscape, CITE_FLASH_CLASS } from './gotoCite';

beforeEach(() => {
  document.body.textContent = '';
});

/** Append a read-only galley fragment node the scroll can target. */
function addGalleyFragment(doc: string, pid: string): HTMLElement {
  const el = document.createElement('div');
  el.setAttribute('data-doc', doc);
  el.setAttribute('data-pid', pid);
  document.body.appendChild(el);
  return el;
}

describe('gotoCite — flip the galley, then wait for the target, then scroll + flash', () => {
  it('read-only doc: setActiveDoc runs BEFORE the scroll, and the target flashes', async () => {
    const el = addGalleyFragment('letter', 'plan-7');
    const scrollSpy = vi.spyOn(el, 'scrollIntoView').mockImplementation(() => {});

    const order: string[] = [];
    const setActiveDoc = vi.fn(() => order.push('setActiveDoc'));
    const scrollManuscriptBlock = vi.fn(() => false);

    await runGotoCite('letter', 'plan-7', {
      setActiveDoc,
      scrollManuscriptBlock,
      // Wrap the default so we can record ordering relative to setActiveDoc.
      scrollGalley: (doc, ref) => {
        order.push('scroll');
        return scrollGalleyRef(doc, ref);
      },
    });

    expect(setActiveDoc).toHaveBeenCalledWith('letter');
    // The flip is observably BEFORE the scroll.
    expect(order).toEqual(['setActiveDoc', 'scroll']);
    expect(scrollSpy).toHaveBeenCalledWith({ block: 'center' });
    expect(el).toHaveClass(CITE_FLASH_CLASS);
    // A read-only ref never touches the manuscript editor.
    expect(scrollManuscriptBlock).not.toHaveBeenCalled();
  });

  it('manuscript ref: flips to the manuscript first, then scrolls the block', async () => {
    const order: string[] = [];
    const setActiveDoc = vi.fn((doc: string) => order.push(`setActiveDoc:${doc}`));
    const scrollManuscriptBlock = vi.fn(() => {
      order.push('scrollBlock');
      return true; // block found
    });

    await runGotoCite('manuscript', 'b1', { setActiveDoc, scrollManuscriptBlock });

    expect(setActiveDoc).toHaveBeenCalledWith('manuscript');
    expect(order).toEqual(['setActiveDoc:manuscript', 'scrollBlock']);
    expect(scrollManuscriptBlock).toHaveBeenCalledWith('b1');
  });

  it('continuity citation redirects to Canon (tab removed, UAT #11) — flips to canon, never continuity', async () => {
    const setActiveDoc = vi.fn();
    const onMiss = vi.fn();
    await runGotoCite('continuity', 'slip-3', {
      setActiveDoc,
      scrollManuscriptBlock: () => false,
      onMiss,
      pollIntervalMs: 5,
      pollTimeoutMs: 30,
    });
    // The tab strip must never land on the off-strip 'continuity' doc.
    expect(setActiveDoc).toHaveBeenCalledWith('canon');
    expect(setActiveDoc).not.toHaveBeenCalledWith('continuity');
    // The continuity ref doesn't exist under canon → the quiet miss fires for canon.
    expect(onMiss).toHaveBeenCalledWith('canon');
  });

  it('an unknown doc is ignored (no throw, no flip, no scroll)', async () => {
    const setActiveDoc = vi.fn();
    const scrollManuscriptBlock = vi.fn(() => false);
    await expect(
      runGotoCite('mystery', 'x', { setActiveDoc, scrollManuscriptBlock }),
    ).resolves.toBeUndefined();
    expect(setActiveDoc).not.toHaveBeenCalled();
    expect(scrollManuscriptBlock).not.toHaveBeenCalled();
  });

  it('WAITS for a late-arriving target: a doc that mounts its fragment a beat later still scrolls', async () => {
    // The doc flipped on, but its read-only body fetches async — the [data-pid]
    // node isn't there at flip time; it appears ~15ms later.
    const setActiveDoc = vi.fn();
    let el: HTMLElement | null = null;
    setTimeout(() => {
      el = addGalleyFragment('letter', 'late-plan');
      vi.spyOn(el, 'scrollIntoView').mockImplementation(() => {});
    }, 15);

    const onMiss = vi.fn();
    await runGotoCite('letter', 'late-plan', {
      setActiveDoc,
      scrollManuscriptBlock: () => false,
      onMiss,
      pollIntervalMs: 5,
      pollTimeoutMs: 500,
    });

    // The target eventually appeared → it was scrolled + flashed, NOT a miss.
    expect(el).not.toBeNull();
    expect(el!.scrollIntoView).toHaveBeenCalledWith({ block: 'center' });
    expect(el).toHaveClass(CITE_FLASH_CLASS);
    expect(onMiss).not.toHaveBeenCalled();
  });

  it('DEFINITIVE miss: the target never appears → onMiss(doc) fires (never a silent no-op)', async () => {
    const onMiss = vi.fn();
    await runGotoCite('manuscript', 'cut-block', {
      setActiveDoc: vi.fn(),
      scrollManuscriptBlock: () => false, // block was cut from the current draft
      onMiss,
      pollIntervalMs: 5,
      pollTimeoutMs: 30,
    });
    expect(onMiss).toHaveBeenCalledWith('manuscript');
  });

  it('STALE letter-pid: a citation to an older review’s letter (pid absent) → onMiss("letter")', async () => {
    // No [data-doc="letter"][data-pid="old-plan-9"] node exists (stale review).
    const onMiss = vi.fn();
    await runGotoCite('letter', 'old-plan-9', {
      setActiveDoc: vi.fn(),
      scrollManuscriptBlock: () => false,
      onMiss,
      pollIntervalMs: 5,
      pollTimeoutMs: 30,
    });
    expect(onMiss).toHaveBeenCalledWith('letter');
  });

  it('scrollGalleyRef returns null (and no throw) when the fragment is not present', () => {
    expect(scrollGalleyRef('canon', 'missing')).toBeNull();
  });

  it('cssEscape is exported and escapes attribute-breaking characters', () => {
    // Shared with ManuscriptEditor — a quote/bracket must not derail an attr selector.
    expect(cssEscape('a"b')).not.toBe('a"b');
  });

  it('flashElement applies the flash class and re-triggers on a repeat call', () => {
    const el = document.createElement('div');
    document.body.appendChild(el);
    flashElement(el);
    expect(el).toHaveClass(CITE_FLASH_CLASS);
    // A second call keeps the class present (retrigger, not a permanent toggle-off).
    flashElement(el);
    expect(el).toHaveClass(CITE_FLASH_CLASS);
  });
});
