import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { useOutlineAutosave } from './useOutlineAutosave';
import * as api from '../api';

describe('useOutlineAutosave', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  test('coalesces rapid edits into a single trailing PUT with the latest blocks', () => {
    const save = vi.spyOn(api, 'saveOutline').mockResolvedValue([]);
    const { result } = renderHook(() => useOutlineAutosave('p1', 800));

    act(() => {
      result.current.schedule([{ n: 1 }]);
      result.current.schedule([{ n: 2 }]);
    });
    expect(save).not.toHaveBeenCalled();      // still within the debounce window

    act(() => vi.advanceTimersByTime(800));
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledWith('p1', [{ n: 2 }]);
  });

  test('flush() saves any pending blocks immediately (used on unmount)', () => {
    const save = vi.spyOn(api, 'saveOutline').mockResolvedValue([]);
    const { result } = renderHook(() => useOutlineAutosave('p1', 800));

    act(() => result.current.schedule([{ n: 1 }]));
    act(() => result.current.flush());
    expect(save).toHaveBeenCalledTimes(1);

    // a second flush with nothing pending is a no-op (no duplicate PUT)
    act(() => result.current.flush());
    expect(save).toHaveBeenCalledTimes(1);
  });

  test('surfaces an error state when the save rejects', async () => {
    vi.spyOn(api, 'saveOutline').mockRejectedValue(new Error('boom'));
    const { result } = renderHook(() => useOutlineAutosave('p1', 800));

    await act(async () => {
      result.current.schedule([{ n: 1 }]);
      vi.advanceTimersByTime(800);
      await Promise.resolve();
    });
    expect(result.current.saveState).toBe('error');
  });
});
