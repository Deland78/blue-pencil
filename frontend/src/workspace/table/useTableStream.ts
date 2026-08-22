/**
 * useTableStream (GW3 Phase 2, Task 6) — the live `table.turn` SSE reducer.
 *
 * The Desk's conversation streams turn by turn over the existing SSE job stack
 * (`GET /jobs/{id}/events`). This hook generalizes JazzRoom's proven turn/delta
 * reducer into a headless hook the Table pane (Task 7) consumes: it turns a
 * `table.turn` job's event stream into an ordered list of live rows a
 * `<ChatTurn>` can render — an in-flight row shows a caret while
 * `streaming && !done`, and a finalized row after reconcile.
 *
 * Event contract (backend Task 4 pipeline):
 *   - `turn` {speaker, seq, state:'start'}  → opens a streaming row.
 *   - `delta` {text}                        → appends to the CURRENTLY OPEN row
 *     (deltas carry no seq; they always target the last un-finalized row).
 *   - `turn` {speaker, seq, state:'end', ledger_entry_id} → finalizes that row,
 *     then RECONCILES it against the persisted turn (see below).
 *   - `status` {status:'done'|'failed'|…}   → terminal; close the stream. On
 *     'failed' we surface a sanitized error (drives the Task-7 error slip).
 *
 * Reconcile — PERSISTED WINS (Task 6 binding): the streamed deltas never carry
 * citations; only the persisted turn does. On a `turn/end` for seq N we fetch
 * the persisted turn (`listTableTurns(projectId, N-1, 1)` → the row with seq N,
 * since the seq discipline guarantees it is persisted BEFORE `turn/end` fires)
 * and replace the live row's text with the authoritative `text`, attaching its
 * `citations`/`quotes`. A failed reconcile keeps the streamed preview (honest
 * fallback) rather than blanking the row.
 *
 * Unlike JazzRoom, the Table pipeline emits NO sentinel completion marker — the
 * `turn` events bracket cleanly — so ALL the sentinel tail-buffer machinery
 * (heldPartialLen / SENTINEL_STRIP) is dropped. This reducer is simpler.
 *
 * Bounded reconnect: a dropped stream (`onerror`) is reopened up to
 * MAX_RECONNECTS times with a linear backoff; the attempt counter resets the
 * moment real turn/delta data arrives. Past the cap we set `connectionLost` and
 * STOP — an honest "reload to catch up" state, never an infinite reopen loop.
 *
 * Fresh-identity `{ jobId }` object-wrap: the stream effect keys on a wrapper
 * object so a reconnect to the SAME job id re-runs the effect (a bare string
 * would collapse to a no-op under Object.is). Cleanup closes the EventSource and
 * clears any pending reconnect timer on unmount / jobId change (no mid-stream
 * leak).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  jobEventsUrl,
  listTableTurns,
  type TableSpeaker,
  type TableTurnKind,
  type TableCitation,
  type TableQuoteWire,
} from '../api';

/**
 * A turn as it streams live (before — and after — it is reconciled against the
 * persisted transcript). Enough for `<ChatTurn>` to render an in-flight row
 * (`streaming && !done` → caret) and a finalized one.
 */
export interface LiveTableTurn {
  seq: number;
  speaker: TableSpeaker;
  text: string;
  /**
   * Finalized (turn/end seen). In-flight ("still streaming") is DERIVED as
   * `!done` — there is no separate `streaming` flag to keep in sync with it.
   */
  done: boolean;
  /**
   * The turn's leg kind, threaded from the `turn` SSE event (Phase 3). A row
   * opens with the start event's `kind` (default `text`); reconcile then copies
   * the AUTHORITATIVE kind from the persisted turn. A non-`text` leg is a paper
   * SLIP — it shows an honest "drafting…" state while streaming (slips render
   * whole on completion, not token-by-token), then the slip from its payload.
   */
  kind?: TableTurnKind;
  /**
   * The persisted turn's typed slip payload (proposal / append / fact / anchor /
   * letter / riff / riff_pitch), copied on reconcile. Absent while streaming — a
   * slip renders from this once the turn finalizes. Phase-4 riff legs and pitches
   * ride the SAME start/delta/end contract, so each reconciles from its own
   * persisted turn with no reducer change (each pitch row has its own seq/end).
   */
  payload?: Record<string, unknown>;
  /** Attached on reconcile from the persisted AI turn (never from deltas). */
  citations?: TableCitation[];
  /** Attached on reconcile from the persisted turn. */
  quotes?: TableQuoteWire[];
}

export interface UseTableStreamArgs {
  /** The `table.turn` job to tail, or null for idle (no EventSource opened). */
  jobId: string | null;
  projectId: string;
}

export interface UseTableStreamResult {
  liveTurns: LiveTableTurn[];
  /** A job is in flight (the stream is open / reconnecting). */
  streaming: boolean;
  /** The job reported a terminal failure. */
  failed: boolean;
  /** A sanitized, user-facing error line (never raw event data). */
  error: string | null;
  /** The stream dropped and exhausted its reconnect budget. */
  connectionLost: boolean;
  /**
   * Clear the reducer (liveTurns / failed / error / connectionLost) and close
   * any open stream — the "Refresh the table" affordance drops stale live rows
   * and a lost/failed state, not just rehydrating the persisted transcript.
   */
  reset: () => void;
}

/** Bounded reconnect (never a zero-delay reopen loop hammering the backend). */
const MAX_RECONNECTS = 3;
const RECONNECT_BASE_MS = 800;

/**
 * The one user-facing line for a failed turn. Deliberately generic — the raw
 * event payload (status codes, stack traces) must never leak to the writer
 * (FDD §2.1: "never a raw HTTP string").
 */
export const STREAM_FAILED_MESSAGE = "The reply couldn't be completed — try again.";

/** Terminal job states that end the stream cleanly (a non-failed close). */
const CLEAN_TERMINAL = new Set(['done', 'canceled']);

export function useTableStream({ jobId, projectId }: UseTableStreamArgs): UseTableStreamResult {
  const [liveTurns, setLiveTurns] = useState<LiveTableTurn[]>([]);
  // Object-wrapped so every (re)open is a FRESH identity: a reconnect to the
  // SAME job id must re-run the stream effect (Object.is would otherwise skip).
  const [stream, setStream] = useState<{ jobId: string } | null>(null);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connectionLost, setConnectionLost] = useState(false);

  const unmountedRef = useRef(false);
  const esRef = useRef<EventSource | null>(null);
  const reconnectAttemptsRef = useRef(0);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The highest SSE event id (the job event seq) seen for THIS job. A reconnect
  // resumes replay AFTER it (so already-delivered events don't re-arrive), and
  // it distinguishes genuinely-new data (id > high-water) from a replay.
  const lastEventIdRef = useRef(-1);
  // Delta coalescing (perf): raw deltas arrive one SSE macrotask at a time, so
  // each would otherwise be its own render. We BUFFER delta text and flush it to
  // the open row once per animation frame — many deltas → one setState. The
  // buffer is flushed synchronously on turn-end / status / teardown so no text
  // is stranded, and if rAF is unavailable we flush inline (still correct).
  const pendingDeltaRef = useRef('');
  const rafHandleRef = useRef<number | null>(null);
  const flushScheduledRef = useRef(false);

  // Mount/unmount hygiene: guard async reconciles and tear down the live
  // EventSource + any pending reconnect timer so a mid-stream unmount can't leak.
  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
      esRef.current?.close();
      esRef.current = null;
      if (reconnectTimerRef.current !== null) {
        clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
    };
  }, []);

  // Sync the stream to the jobId prop. Every jobId change resets the reducer
  // (fresh rows, cleared error/reconnect budget) and opens (or, for null, does
  // not open) the stream.
  useEffect(() => {
    setLiveTurns([]);
    setFailed(false);
    setError(null);
    setConnectionLost(false);
    reconnectAttemptsRef.current = 0;
    lastEventIdRef.current = -1;
    pendingDeltaRef.current = '';
    flushScheduledRef.current = false;
    if (reconnectTimerRef.current !== null) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    setStream(jobId ? { jobId } : null);
  }, [jobId]);

  // Imperative teardown: close the live stream, cancel any pending reconnect,
  // and blank the reducer. Used by "Refresh the table" to drop stale live rows
  // plus a failed/lost state (not merely rehydrate the persisted transcript).
  const reset = useCallback(() => {
    esRef.current?.close();
    esRef.current = null;
    if (reconnectTimerRef.current !== null) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    reconnectAttemptsRef.current = 0;
    lastEventIdRef.current = -1;
    pendingDeltaRef.current = '';
    flushScheduledRef.current = false;
    if (rafHandleRef.current !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(rafHandleRef.current);
    }
    rafHandleRef.current = null;
    setLiveTurns([]);
    setFailed(false);
    setError(null);
    setConnectionLost(false);
    setStream(null);
  }, []);

  // The live stream. Keyed on the fresh-identity wrapper (+ projectId, which is
  // stable in practice) so a reconnect re-runs it.
  useEffect(() => {
    if (!stream || typeof EventSource === 'undefined') return;
    const activeJobId = stream.jobId;
    // Resume AFTER the last id we saw so a reconnect never re-delivers events we
    // already reduced (first open: high-water is -1 → replay from the start).
    const es = new EventSource(jobEventsUrl(activeJobId, lastEventIdRef.current));
    esRef.current = es;

    const close = () => {
      es.close();
      if (esRef.current === es) esRef.current = null;
    };

    // Record an event's SSE id. A GENUINELY-NEW id (past the high-water mark)
    // both advances the resume cursor AND clears the reconnect streak — the
    // stream is demonstrably healthy. A replayed id (≤ high-water, re-delivered
    // after a reconnect) must NOT reset the budget, or a flapping stream that
    // only ever replays could dodge the connection-lost dead-end forever. An
    // id-less event can't be proven a replay, so it counts as healthy.
    const noteEventId = (ev: MessageEvent) => {
      const raw = ev.lastEventId;
      const id = raw ? Number(raw) : NaN;
      if (Number.isNaN(id)) {
        reconnectAttemptsRef.current = 0;
        return;
      }
      if (id > lastEventIdRef.current) {
        lastEventIdRef.current = id;
        reconnectAttemptsRef.current = 0;
      }
    };

    // Persisted-wins reconcile: fetch the turn with seq N and overwrite the live
    // row's text + attach its citations/quotes. A failure keeps the streamed
    // preview rather than blanking the row.
    const reconcile = async (seq: number) => {
      try {
        const page = await listTableTurns(projectId, seq - 1, 1);
        if (unmountedRef.current) return;
        // EXACT seq only: a page that doesn't carry seq N must not clobber the
        // row with the wrong turn — keep the streamed preview (already done).
        const persisted = page.find((t) => t.seq === seq);
        if (!persisted) return;
        setLiveTurns((prev) =>
          prev.map((row) =>
            row.seq === seq
              ? {
                  ...row,
                  text: persisted.text,
                  citations: persisted.citations,
                  quotes: persisted.quotes,
                  // A completed SLIP renders from its persisted payload + kind —
                  // both MUST be copied here or a finalized slip has nothing to
                  // render (the streamed deltas never carry them).
                  payload: persisted.payload,
                  kind: persisted.kind,
                  done: true,
                }
              : row,
          ),
        );
      } catch {
        /* keep the streamed preview — the row is still finalized (done) */
      }
    };

    // Apply the buffered delta text to the CURRENTLY OPEN row (the last row not
    // yet finalized) in ONE setState — coalescing every delta seen this frame.
    const flushDeltas = () => {
      const buffered = pendingDeltaRef.current;
      if (!buffered) return;
      pendingDeltaRef.current = '';
      setLiveTurns((prev) => {
        for (let i = prev.length - 1; i >= 0; i -= 1) {
          if (!prev[i].done) {
            const next = [...prev];
            next[i] = { ...next[i], text: next[i].text + buffered };
            return next;
          }
        }
        return prev;
      });
    };
    const cancelScheduledFlush = () => {
      if (rafHandleRef.current !== null && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(rafHandleRef.current);
      }
      rafHandleRef.current = null;
      flushScheduledRef.current = false;
    };
    const scheduleFlush = () => {
      if (flushScheduledRef.current) return;
      // No rAF (or a synchronous test stub): flush inline — still correct.
      if (typeof requestAnimationFrame !== 'function') {
        flushDeltas();
        return;
      }
      flushScheduledRef.current = true;
      rafHandleRef.current = requestAnimationFrame(() => {
        flushScheduledRef.current = false;
        rafHandleRef.current = null;
        flushDeltas();
      });
    };

    es.addEventListener('turn', (ev: MessageEvent) => {
      let d: { speaker?: TableSpeaker; seq?: number; state?: 'start' | 'end'; kind?: TableTurnKind };
      try {
        d = JSON.parse(ev.data);
      } catch {
        return;
      }
      // Real data → maybe clear the drop streak (only if genuinely new).
      noteEventId(ev);
      if (d.state === 'start' && typeof d.seq === 'number' && d.speaker) {
        const seq = d.seq;
        const speaker = d.speaker;
        // The start event names the leg kind (Phase 3). Default to `text` so a
        // legacy start with no kind still opens as prose. A non-`text` row is a
        // slip — it shows "drafting…" until reconcile lands its payload.
        const kind = d.kind ?? 'text';
        // Idempotent: a replayed start for a seq we already opened must not add
        // a duplicate row.
        setLiveTurns((prev) =>
          prev.some((row) => row.seq === seq)
            ? prev
            : [...prev, { seq, speaker, text: '', done: false, kind }],
        );
      } else if (d.state === 'end' && typeof d.seq === 'number') {
        const seq = d.seq;
        // Land any buffered deltas on the OPEN row before it freezes, then
        // finalize it (caret off) even before the reconcile resolves; the
        // reconcile then swaps in the authoritative text.
        flushDeltas();
        setLiveTurns((prev) =>
          prev.map((row) => (row.seq === seq ? { ...row, done: true } : row)),
        );
        void reconcile(seq);
      }
    });

    es.addEventListener('delta', (ev: MessageEvent) => {
      let d: { text?: string };
      try {
        d = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (typeof d.text !== 'string' || d.text.length === 0) return;
      noteEventId(ev);
      // Buffer + coalesce; the frame flush appends to the open row.
      pendingDeltaRef.current += d.text;
      scheduleFlush();
    });

    es.addEventListener('status', (ev: MessageEvent) => {
      let d: { status?: string };
      try {
        d = JSON.parse(ev.data);
      } catch {
        return;
      }
      noteEventId(ev);
      if (d.status === 'failed') {
        close();
        // Land any buffered partial text, then freeze any still-open row so a
        // failed leg never leaves an immortal caret blinking under a dead stream.
        flushDeltas();
        setLiveTurns((prev) =>
          prev.map((row) => (row.done ? row : { ...row, done: true })),
        );
        setFailed(true);
        setError(STREAM_FAILED_MESSAGE);
        setStream(null);
      } else if (d.status && CLEAN_TERMINAL.has(d.status)) {
        close();
        flushDeltas();
        setStream(null);
      }
    });

    es.onerror = () => {
      // The browser also fires onerror on a normal end-of-stream close, but the
      // Table stream ends via a terminal `status` event (which already closed +
      // nulled the stream). If we still hold this ES, treat the error as a real
      // drop and reconnect with a bounded linear backoff.
      close();
      const attempts = reconnectAttemptsRef.current + 1;
      reconnectAttemptsRef.current = attempts;
      if (attempts > MAX_RECONNECTS) {
        // Honest, recoverable dead-end — the transcript is safe on the server.
        setConnectionLost(true);
        setStream(null);
        return;
      }
      reconnectTimerRef.current = setTimeout(() => {
        reconnectTimerRef.current = null;
        if (unmountedRef.current) return;
        // Fresh identity re-runs this effect against the same job id.
        setStream({ jobId: activeJobId });
      }, RECONNECT_BASE_MS * attempts);
    };

    return () => {
      // Flush any buffered deltas before tearing down (no text stranded), then
      // cancel the pending frame so it can't fire against a closed stream.
      flushDeltas();
      cancelScheduledFlush();
      es.close();
      if (esRef.current === es) esRef.current = null;
    };
  }, [stream, projectId]);

  return { liveTurns, streaming: stream !== null, failed, error, connectionLost, reset };
}
