/**
 * useGalleyDoc (GW3 Phase 1, Group A) — the per-request project guard.
 *
 * Proves the load-bearing invariant: a slow response for project A, arriving
 * after the hook has moved on to project B, is DROPPED — it never commits into
 * B's state (the concept data-corruption path). Also covers retry.
 */
import { describe, it, expect, vi } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';
import { useGalleyDoc } from './useGalleyDoc';
import { ManuscriptApiError } from '../api';

/** A manually-resolvable promise. */
function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('useGalleyDoc — per-request project guard', () => {
  it('drops a stale project-A response that resolves after a switch to B', async () => {
    const a = deferred<string>();
    const b = deferred<string>();
    const fetch = vi.fn((projectId: string) =>
      projectId === 'A' ? a.promise : b.promise,
    );

    const { result, rerender } = renderHook(({ pid }) => useGalleyDoc(pid, fetch), {
      initialProps: { pid: 'A' },
    });
    expect(result.current.loading).toBe(true);

    // Switch to B before A ever resolves.
    rerender({ pid: 'B' });
    // B lands.
    await act(async () => {
      b.resolve('B-DATA');
      await b.promise;
    });
    await waitFor(() => expect(result.current.data).toBe('B-DATA'));

    // A resolves LATE — it must be dropped, never overwrite B.
    await act(async () => {
      a.resolve('A-DATA');
      await a.promise;
    });
    expect(result.current.data).toBe('B-DATA');
  });

  it('surfaces an honest error and retry re-runs the fetch', async () => {
    const fetch = vi
      .fn<(pid: string) => Promise<string>>()
      .mockRejectedValueOnce(new ManuscriptApiError(500, 'boom'))
      .mockResolvedValueOnce('ok');

    const { result } = renderHook(() => useGalleyDoc('A', fetch));
    await waitFor(() => expect(result.current.error).toBe('boom'));
    expect(result.current.data).toBeNull();

    act(() => result.current.retry());
    await waitFor(() => expect(result.current.data).toBe('ok'));
    expect(result.current.error).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
