import { describe, expect, test } from 'vitest';
import { nextStatus, STATUS_LABEL, OUTLINE_STATUSES, outlineSchema } from './outlineSchema';

describe('outline status model', () => {
  test('status cycles new -> draft -> done -> new', () => {
    expect(nextStatus('new')).toBe('draft');
    expect(nextStatus('draft')).toBe('done');
    expect(nextStatus('done')).toBe('new');
  });

  test('labels are the human words (meaning lives in the label, CVD-safe)', () => {
    expect(STATUS_LABEL).toMatchObject({ new: 'New', draft: 'Draft', done: 'Completed' });
  });

  test('the three statuses are exactly new/draft/done', () => {
    expect([...OUTLINE_STATUSES]).toEqual(['new', 'draft', 'done']);
  });
});

describe('outlineSchema', () => {
  test('registers the custom outlineItem block', () => {
    expect(outlineSchema.blockSchema.outlineItem).toBeDefined();
    // the status prop is declared with a "new" default
    expect(outlineSchema.blockSchema.outlineItem.propSchema.status.default).toBe('new');
  });
});
