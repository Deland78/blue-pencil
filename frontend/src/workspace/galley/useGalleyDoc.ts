/**
 * useGalleyDoc (GW3 Phase 1, post-review Group A) — the per-request project
 * guard for the read-only galley documents.
 *
 * THE BUG this closes: a galley doc's fetch carries no per-request identity, so
 * a slow `getConcept(A)` / `browseCanon(A)` / `listJobs(A)` response can commit
 * into project B's state after the writer switches manuscripts. For the concept
 * that is data corruption — the next autosave would PUT A's blocks into B.
 *
 * THE GUARD: every fetch captures a monotonically increasing request id (and the
 * projectId it was issued for). A response commits ONLY if it is still the LATEST
 * request — any earlier request (a previous projectId, or a superseded retry)
 * silently drops its result. The in-flight fetch is also aborted on teardown /
 * projectId change, so a well-behaved fetcher can bail early.
 *
 * Scope: the LOAD path only. The concept doc keeps its own save / 409-rebase
 * machinery; this hook just feeds it the initial (guarded) document.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { errText } from '../api';

export interface GalleyDocState<T> {
  /** The latest committed payload for the CURRENT project, or null before it lands. */
  data: T | null;
  loading: boolean;
  /** An honest, human-readable failure line (never a raw HTTP status). */
  error: string | null;
  /** Re-run the fetch from scratch (the error/empty state's "Try again") —
   *  shows the loading skeleton and clears any prior error. */
  retry: () => void;
  /** SILENT resync (no skeleton, current data stays on screen) after a
   *  successful in-place mutation. A resync failure is swallowed. */
  refetch: () => void;
}

/**
 * Load a per-project galley document under a strict cross-project guard.
 *
 * @param projectId the project whose document to fetch — a change re-fetches.
 * @param fetch     `(projectId, signal?) => Promise<T>`; the signal aborts on
 *                  teardown / project switch. Its identity is captured in a ref,
 *                  so an inline lambda never causes a spurious re-fetch — only
 *                  `projectId` or an explicit `retry()` does.
 */
export function useGalleyDoc<T>(
  projectId: string,
  fetch: (projectId: string, signal?: AbortSignal) => Promise<T>,
): GalleyDocState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  // The fetcher is read through a ref so a fresh inline lambda each render does
  // not re-arm the effect (which would re-fetch on every parent render).
  const fetchRef = useRef(fetch);
  fetchRef.current = fetch;

  // Monotonic request id: a response commits only when it is still the latest.
  const requestIdRef = useRef(0);

  useEffect(() => {
    const requestId = ++requestIdRef.current;
    const requestProject = projectId;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void (async () => {
      try {
        const result = await fetchRef.current(requestProject, controller.signal);
        // Commit ONLY if this is the latest request for the current project —
        // a stale A-response arriving after a switch to B must never land.
        if (requestId !== requestIdRef.current) return;
        setData(result);
      } catch (err) {
        if (requestId !== requestIdRef.current) return;
        if (controller.signal.aborted) return;
        setData(null);
        setError(errText(err));
      } finally {
        if (requestId === requestIdRef.current) setLoading(false);
      }
    })();
    return () => {
      // Supersede any in-flight request and let a cooperative fetcher bail.
      controller.abort();
    };
  }, [projectId, reloadKey]);

  const retry = useCallback(() => setReloadKey((k) => k + 1), []);

  // A SILENT resync for use after a successful in-place mutation — the writer
  // just changed the doc and shouldn't watch the whole surface blink to a
  // skeleton. Shares the monotonic request-id guard, so a resync superseded by
  // a project switch (or a fresh load/retry) never commits. A resync FAILURE is
  // swallowed: the mutation already succeeded and the current list is still
  // valid — the top-level loading/error belong to the load path, not here.
  const refetch = useCallback(() => {
    const requestId = ++requestIdRef.current;
    const requestProject = projectId;
    void (async () => {
      try {
        const result = await fetchRef.current(requestProject);
        if (requestId !== requestIdRef.current) return;
        setData(result);
        setError(null);
      } catch {
        // keep the current data; a later load/retry resurfaces any real failure.
      }
    })();
  }, [projectId]);

  return { data, loading, error, retry, refetch };
}
