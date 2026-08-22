/**
 * applyAcceptedProposal (GW3 Phase 3, "The Slips", review A).
 *
 * After a proposal/append Accept lands on the server the manuscript moved; the
 * galley must re-fetch and re-render it. This is the SAME never-rewrite dance the
 * HistoryRail restore path runs, extracted so its ordering can be unit-tested:
 *
 *  1. acquire the reference-counted pen freeze (the editor goes read-only for the
 *     whole round-trip, so a keystroke landing mid-swap can't be clobbered);
 *  2. FLUSH any pending autosave FIRST — an un-debounced edit in the editor is
 *     pushed to the server BEFORE the re-fetch, so the fetched manuscript includes
 *     it. A FAILED flush aborts the refresh (the unsaved text exists only in the
 *     editor; applyBlocks would destroy it — the applied proposal is safe on the
 *     server and simply shows on the next load);
 *  3. re-fetch the manuscript, flip the galley to it, and apply the fresh blocks
 *     (this reuses WorkspacePage's `applyRestoredBlocks`, which flushSyncs the tab
 *     flip so TipTap's position APIs never run against a display:none subtree);
 *  4. scroll + flash the block that changed/landed;
 *  5. release the freeze on every path (abort / error / success).
 */
import { getManuscript, type Block, type Manuscript } from './api';

export interface ApplyAcceptedProposalDeps {
  projectId: string;
  /** Settle any pending autosave; resolves TRUE only when the editor state is on the server. */
  flushEditor: () => Promise<boolean>;
  /** Reference-counted pen freeze (WorkspacePage owns the shared editor + count). */
  acquireEditorFreeze: () => void;
  releaseEditorFreeze: () => void;
  /** Flip the galley to the manuscript + apply the fresh blocks (flushSync inside). */
  applyRestoredBlocks: (blocks: Block[], updatedAt?: string) => void;
  /** Scroll + flash a block by id once it has re-rendered. */
  scrollToBlock: (blockId: string) => void;
  /** Injectable for tests; defaults to the real endpoint. */
  fetchManuscript?: (projectId: string) => Promise<Manuscript>;
  /** Injectable for tests; defaults to requestAnimationFrame. */
  raf?: (cb: () => void) => void;
}

export async function applyAcceptedProposal(
  deps: ApplyAcceptedProposalDeps,
  blockId?: string,
): Promise<void> {
  const {
    projectId,
    flushEditor,
    acquireEditorFreeze,
    releaseEditorFreeze,
    applyRestoredBlocks,
    scrollToBlock,
    fetchManuscript = getManuscript,
    raf = (cb: () => void) => requestAnimationFrame(cb),
  } = deps;

  acquireEditorFreeze();
  try {
    // Leg 1: flush BEFORE the re-fetch so an un-debounced edit is versioned and
    // included in the fetched manuscript — never overwritten by applyBlocks.
    const flushed = await flushEditor();
    if (!flushed) return; // the applied change is safe on the server; refresh later
    // Leg 2: the manuscript moved on the server — re-fetch, flip, apply.
    const ms = await fetchManuscript(projectId);
    applyRestoredBlocks(ms.blocks, ms.updated_at);
    if (blockId) {
      // The applied blocks land via setContent; wait a frame so the block's DOM
      // node exists before scrolling + flashing it.
      raf(() => scrollToBlock(blockId));
    }
  } catch {
    // Honest no-op: the edit is safe on the server; the galley simply stays
    // as-is until the next load/refresh (never a crash).
  } finally {
    releaseEditorFreeze();
  }
}
