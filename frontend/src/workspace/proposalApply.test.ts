import { describe, it, expect, vi } from 'vitest';

import { applyAcceptedProposal, type ApplyAcceptedProposalDeps } from './proposalApply';
import type { Manuscript } from './api';

function ms(): Manuscript {
  return {
    id: 'm1',
    project_id: 'p1',
    kind: 'manuscript',
    blocks: [{ id: 'b4', type: 'paragraph', text: 'landed', origin: 'writer' }],
    version_count: 1,
    word_count: 1,
    updated_at: '2026-07-11T13:00:00.000Z',
  } as unknown as Manuscript;
}

/** A deps bundle whose calls all push onto a shared order log. */
function mkDeps(over: Partial<ApplyAcceptedProposalDeps> = {}) {
  const order: string[] = [];
  const fetchManuscript = vi.fn(async () => {
    order.push('fetch');
    return ms();
  });
  const flushEditor = vi.fn(async () => {
    order.push('flush');
    return true;
  });
  const acquireEditorFreeze = vi.fn(() => order.push('acquire'));
  const releaseEditorFreeze = vi.fn(() => order.push('release'));
  const applyRestoredBlocks = vi.fn(() => order.push('apply'));
  const scrollToBlock = vi.fn(() => order.push('scroll'));
  const deps: ApplyAcceptedProposalDeps = {
    projectId: 'p1',
    flushEditor,
    acquireEditorFreeze,
    releaseEditorFreeze,
    applyRestoredBlocks,
    scrollToBlock,
    fetchManuscript,
    // Run the raf callback synchronously so scroll ordering is observable.
    raf: (cb) => cb(),
    ...over,
  };
  return { deps, order, fetchManuscript, flushEditor, acquireEditorFreeze, releaseEditorFreeze, applyRestoredBlocks, scrollToBlock };
}

describe('applyAcceptedProposal — the accept refresh preserves unsaved typing', () => {
  it('flushes BEFORE re-fetching the manuscript (an un-debounced edit is versioned first)', async () => {
    const h = mkDeps();
    await applyAcceptedProposal(h.deps, 'b4');
    // The flush must push pending autosave BEFORE the re-fetch, so the fetched
    // manuscript includes it and applyBlocks can't clobber the keystroke.
    expect(h.order.indexOf('flush')).toBeLessThan(h.order.indexOf('fetch'));
    expect(h.flushEditor).toHaveBeenCalledTimes(1);
  });

  it('freezes the pen for the whole swap: acquire before apply, release after', async () => {
    const h = mkDeps();
    await applyAcceptedProposal(h.deps, 'b4');
    expect(h.order.indexOf('acquire')).toBeLessThan(h.order.indexOf('apply'));
    expect(h.order.indexOf('apply')).toBeLessThan(h.order.indexOf('release'));
    expect(h.acquireEditorFreeze).toHaveBeenCalledTimes(1);
    expect(h.releaseEditorFreeze).toHaveBeenCalledTimes(1);
  });

  it('applies the fresh blocks + staleness token, then scrolls the landed block', async () => {
    const h = mkDeps();
    await applyAcceptedProposal(h.deps, 'b4');
    expect(h.applyRestoredBlocks).toHaveBeenCalledWith(
      [{ id: 'b4', type: 'paragraph', text: 'landed', origin: 'writer' }],
      '2026-07-11T13:00:00.000Z',
    );
    expect(h.scrollToBlock).toHaveBeenCalledWith('b4');
  });

  it('a FAILED flush aborts the refresh (never overwrites unsaved text) but still releases the freeze', async () => {
    const h = mkDeps({ flushEditor: vi.fn(async () => false) });
    await applyAcceptedProposal(h.deps, 'b4');
    expect(h.fetchManuscript).not.toHaveBeenCalled();
    expect(h.applyRestoredBlocks).not.toHaveBeenCalled();
    expect(h.releaseEditorFreeze).toHaveBeenCalledTimes(1);
  });

  it('releases the freeze even when the re-fetch throws', async () => {
    const h = mkDeps({ fetchManuscript: vi.fn(async () => { throw new Error('offline'); }) });
    await applyAcceptedProposal(h.deps, 'b4');
    expect(h.applyRestoredBlocks).not.toHaveBeenCalled();
    expect(h.releaseEditorFreeze).toHaveBeenCalledTimes(1);
  });
});
