import type { ReviewSummary } from './api';

/**
 * Pick which review the manuscript hangs its margin anchors on.
 *
 * The newest review by ``created_at`` whose read actually FINISHED
 * (``status === 'done'``, the terminal success value), falling back to the newest
 * overall when none are done (so the first-run empty/loading state is preserved).
 *
 * F1 (GW3.2 review): a TOCTOU-aborted duplicate or a FAILED concept read is newest
 * by ``created_at`` yet carries no anchors — selecting it permanently shadowed the
 * last GOOD letter and evicted its margin anchors. Skipping to the newest DONE
 * review keeps the good letter's anchors on the page until a real new read lands.
 */
export function selectNewestReview(
  list: ReviewSummary[],
): ReviewSummary | undefined {
  const byRecency = [...list].sort(
    (a, b) => (Date.parse(b.created_at ?? '') || 0) - (Date.parse(a.created_at ?? '') || 0),
  );
  return byRecency.find((r) => r.status === 'done') ?? byRecency[0];
}
