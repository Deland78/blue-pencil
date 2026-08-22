import { describe, it, expect } from 'vitest';

import { selectNewestReview } from './selectNewestReview';
import type { ReviewSummary } from './api';

function rev(o: Partial<ReviewSummary> & { id: string }): ReviewSummary {
  return {
    version_number: null,
    depth: 'letter',
    severity_counts: {},
    status: 'done',
    ...o,
  };
}

describe('selectNewestReview (F1: failed-review shadow)', () => {
  it('a newer FAILED read does not shadow the older DONE letter', () => {
    const list = [
      rev({ id: 'good', status: 'done', created_at: '2026-07-18T10:00:00.000Z' }),
      rev({ id: 'aborted', status: 'failed', created_at: '2026-07-18T12:00:00.000Z' }),
    ];
    expect(selectNewestReview(list)?.id).toBe('good');
  });

  it('all reads FAILED → the newest failed is returned (no crash / undefined-deref)', () => {
    const list = [
      rev({ id: 'old', status: 'failed', created_at: '2026-07-18T10:00:00.000Z' }),
      rev({ id: 'new', status: 'failed', created_at: '2026-07-18T12:00:00.000Z' }),
    ];
    expect(selectNewestReview(list)?.id).toBe('new');
  });

  it('empty list → undefined', () => {
    expect(selectNewestReview([])).toBeUndefined();
  });
});
