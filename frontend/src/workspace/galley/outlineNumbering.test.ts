import { describe, expect, test } from 'vitest';
import { buildOutlineNumbers, numbersEqual, type NumberedBlock } from './outlineNumbering';

const item = (id: string, children: NumberedBlock[] = []): NumberedBlock => ({
  id,
  type: 'outlineItem',
  children,
});

describe('buildOutlineNumbers', () => {
  test('numbers a flat list 1, 2, 3', () => {
    const nums = buildOutlineNumbers([item('a'), item('b'), item('c')]);
    expect(nums.get('a')).toBe('1');
    expect(nums.get('b')).toBe('2');
    expect(nums.get('c')).toBe('3');
  });

  test('nests as 1 / 1.1 / 1.2 / 1.2.1 / 2', () => {
    const tree = [
      item('a', [
        item('a1'),
        item('a2', [item('a2a')]),
      ]),
      item('b'),
    ];
    const nums = buildOutlineNumbers(tree);
    expect(nums.get('a')).toBe('1');
    expect(nums.get('a1')).toBe('1.1');
    expect(nums.get('a2')).toBe('1.2');
    expect(nums.get('a2a')).toBe('1.2.1');
    expect(nums.get('b')).toBe('2');
  });

  test('a stray non-outline block takes no index and is transparent to its children', () => {
    const stray: NumberedBlock = { id: 's', type: 'paragraph', children: [item('s1')] };
    const nums = buildOutlineNumbers([item('a'), stray, item('b')]);
    expect(nums.get('a')).toBe('1');
    expect(nums.has('s')).toBe(false); // paragraph is not numbered
    expect(nums.get('b')).toBe('2'); // the paragraph did not consume index 2
    expect(nums.get('s1')).toBe('1'); // defensive prefix pass-through
  });

  test('empty input yields an empty map', () => {
    expect(buildOutlineNumbers([]).size).toBe(0);
  });
});

describe('numbersEqual', () => {
  test('true for identical maps, false when a number moves', () => {
    const a = buildOutlineNumbers([item('x'), item('y')]);
    const b = buildOutlineNumbers([item('x'), item('y')]);
    expect(numbersEqual(a, b)).toBe(true);
    // Reorder: y becomes 1, x becomes 2 → not equal.
    const c = buildOutlineNumbers([item('y'), item('x')]);
    expect(numbersEqual(a, c)).toBe(false);
  });

  test('false when sizes differ', () => {
    const a = buildOutlineNumbers([item('x')]);
    const b = buildOutlineNumbers([item('x'), item('y')]);
    expect(numbersEqual(a, b)).toBe(false);
  });
});
