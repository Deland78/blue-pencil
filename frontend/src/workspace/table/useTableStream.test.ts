/**
 * useTableStream (GW3 Phase 2, Task 6) — the live `table.turn` SSE reducer.
 *
 * jsdom has no EventSource, so a FakeEventSource is stubbed in (the JobTray
 * pattern) to drive the stream branch. These tests pin the reducer contract:
 *  1. turn/start opens a streaming row; delta appends; turn/end finalizes it.
 *  2. turn/end reconciles against the persisted turn — PERSISTED WINS (the
 *     streamed text is replaced and its citations attached).
 *  3. status:'failed' closes the stream + surfaces a SANITIZED error (never the
 *     raw event data).
 *  4. status:'done' closes the stream.
 *  5. bounded reconnect: three drops reopen the stream (≤ the bound); a 4th
 *     drop sets connectionLost and stops (no infinite reopen loop).
 *  6. mid-stream unmount closes the stream (no leak, no throw).
 *  7. "both": editor then writer brackets on ONE stream → two rows in seq order.
 *  8. no marker/sentinel text ever leaks into a row.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';
import { useTableStream } from './useTableStream';
import type { TableTurn } from '../api';
import { listTableTurns } from '../api';

// ---------------------------------------------------------------------------
// api mock: keep everything real (jobEventsUrl), stub only listTableTurns.
// ---------------------------------------------------------------------------
vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return { ...actual, listTableTurns: vi.fn() };
});

const listTableTurnsMock = vi.mocked(listTableTurns);

// ---------------------------------------------------------------------------
// FakeEventSource (JobTray.test pattern)
// ---------------------------------------------------------------------------

type Listener = (ev: MessageEvent) => void;

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  url: string;
  closed = false;
  onerror: (() => void) | null = null;
  private listeners: Record<string, Listener[]> = {};

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  addEventListener(kind: string, cb: Listener) {
    (this.listeners[kind] ??= []).push(cb);
  }

  close() {
    this.closed = true;
  }

  /**
   * Emit an event. `id` is the SSE `id:` field — the browser surfaces it as
   * `MessageEvent.lastEventId` (a STRING; '' when absent), which the reducer
   * uses to resume replay and to distinguish genuinely-new data from replays.
   */
  emit(kind: string, data: unknown, id?: number | string) {
    const lastEventId = id === undefined ? '' : String(id);
    (this.listeners[kind] ?? []).forEach((cb) =>
      cb({ data: JSON.stringify(data), lastEventId } as MessageEvent),
    );
  }

  fail() {
    this.onerror?.();
  }
}

/** The `last_event_id` query param the reducer asked this stream to resume from. */
function resumeIdOf(es: FakeEventSource): string | null {
  return new URL(es.url).searchParams.get('last_event_id');
}

const lastES = () => FakeEventSource.instances[FakeEventSource.instances.length - 1];

function makePersisted(over: Partial<TableTurn> = {}): TableTurn {
  return {
    id: `t${over.seq ?? 1}`,
    project_id: 'p1',
    seq: 1,
    speaker: 'editor',
    kind: 'text',
    text: 'persisted text',
    quotes: [],
    addressed: null,
    ...over,
  };
}

beforeEach(() => {
  FakeEventSource.instances = [];
  listTableTurnsMock.mockReset();
  listTableTurnsMock.mockResolvedValue([]);
  vi.stubGlobal('EventSource', FakeEventSource);
  // Deltas are coalesced through requestAnimationFrame; run the frame callback
  // synchronously so each delta flushes within its `act()` (deterministic).
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
    cb(0);
    return 1;
  });
  vi.stubGlobal('cancelAnimationFrame', () => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

// ---------------------------------------------------------------------------

describe('useTableStream', () => {
  it('opens a streaming row on turn/start, appends deltas, finalizes on turn/end', async () => {
    const { result } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'start' }));
    expect(result.current.liveTurns).toHaveLength(1);
    expect(result.current.liveTurns[0].speaker).toBe('editor');
    // In-flight is derived as !done — there is no per-row `streaming` flag.
    expect(result.current.liveTurns[0].done).toBe(false);
    expect(result.current.streaming).toBe(true);

    act(() => es.emit('delta', { text: 'Hello ' }));
    act(() => es.emit('delta', { text: 'world' }));
    expect(result.current.liveTurns[0].text).toBe('Hello world');

    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'end', ledger_entry_id: 'L1' }));
    await waitFor(() => expect(result.current.liveTurns[0].done).toBe(true));
  });

  it('reconciles turn/end against the persisted turn — persisted text + citations win', async () => {
    listTableTurnsMock.mockResolvedValue([
      makePersisted({
        seq: 1,
        speaker: 'editor',
        text: 'the authoritative persisted reply',
        citations: [{ doc: 'manuscript', ref_id: 'b7' }],
      }),
    ]);

    const { result } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'start' }));
    act(() => es.emit('delta', { text: 'streamed draft that should be overwritten' }));
    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'end' }));

    await waitFor(() =>
      expect(result.current.liveTurns[0].text).toBe('the authoritative persisted reply'),
    );
    // The streamed preview text was overwritten (persisted wins).
    expect(result.current.liveTurns[0].text).not.toContain('streamed draft');
    expect(result.current.liveTurns[0].citations).toEqual([{ doc: 'manuscript', ref_id: 'b7' }]);
    // Fetched the persisted turn by seq (afterSeq = N-1, limit 1).
    expect(listTableTurnsMock).toHaveBeenCalledWith('p1', 0, 1);
  });

  it('closes the stream and surfaces a sanitized error on status:failed', async () => {
    const { result } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    const rawData = { status: 'failed', detail: 'boom stack trace 500' };
    act(() => es.emit('status', rawData));

    expect(es.closed).toBe(true);
    expect(result.current.failed).toBe(true);
    expect(result.current.streaming).toBe(false);
    expect(result.current.error).toBeTruthy();
    // The raw event payload must NOT leak into the user-facing error.
    expect(result.current.error).not.toContain('boom');
    expect(result.current.error).not.toBe(JSON.stringify(rawData));
  });

  it('closes the stream on status:done', async () => {
    const { result } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('status', { status: 'done' }));

    expect(es.closed).toBe(true);
    expect(result.current.streaming).toBe(false);
    expect(result.current.failed).toBe(false);
  });

  it('bounded reconnect: three drops reopen the stream, a fourth sets connectionLost', () => {
    vi.useFakeTimers();
    const { result } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    expect(FakeEventSource.instances).toHaveLength(1);

    // Three consecutive drops, each re-opening after its linear backoff.
    for (let attempt = 1; attempt <= 3; attempt += 1) {
      act(() => lastES().fail());
      act(() => vi.advanceTimersByTime(800 * attempt));
    }
    expect(FakeEventSource.instances).toHaveLength(4); // 1 original + 3 reopens
    expect(result.current.connectionLost).toBe(false);

    // The fourth drop exceeds the bound → honest connection-lost, no new stream.
    act(() => lastES().fail());
    expect(result.current.connectionLost).toBe(true);
    expect(FakeEventSource.instances).toHaveLength(4);
    expect(result.current.streaming).toBe(false);
  });

  it('closes the stream on unmount without throwing', async () => {
    const { unmount } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    expect(() => unmount()).not.toThrow();
    expect(es.closed).toBe(true);
  });

  it('handles editor-then-writer brackets on ONE stream as two rows in seq order', async () => {
    listTableTurnsMock.mockImplementation((_p, afterSeq) =>
      Promise.resolve([
        afterSeq === 0
          ? makePersisted({ seq: 1, speaker: 'editor', text: 'editor final' })
          : makePersisted({ seq: 2, speaker: 'writer', text: 'writer final' }),
      ]),
    );

    const { result } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'start' }));
    act(() => es.emit('delta', { text: 'editor riffs' }));
    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'end' }));
    act(() => es.emit('turn', { speaker: 'writer', seq: 2, state: 'start' }));
    act(() => es.emit('delta', { text: 'writer answers' }));
    act(() => es.emit('turn', { speaker: 'writer', seq: 2, state: 'end' }));

    await waitFor(() => expect(result.current.liveTurns).toHaveLength(2));
    // Still ONE EventSource for both turns.
    expect(FakeEventSource.instances).toHaveLength(1);
    expect(result.current.liveTurns.map((t) => t.seq)).toEqual([1, 2]);
    expect(result.current.liveTurns.map((t) => t.speaker)).toEqual(['editor', 'writer']);
  });

  it('never injects marker/sentinel text into a row — deltas render as exact prose', async () => {
    const { result } = renderHook(() =>
      useTableStream({ jobId: 'j1', projectId: 'p1' }),
    );
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'writer', seq: 1, state: 'start' }));
    act(() => es.emit('delta', { text: 'The rain fell hard. ' }));
    act(() => es.emit('delta', { text: 'She turned away.' }));

    const text = result.current.liveTurns[0].text;
    expect(text).toBe('The rain fell hard. She turned away.');
    expect(text).not.toMatch(/\[[A-Z_]+\]/); // no bracketed sentinel artifact
  });

  // ---- GROUP C: stream robustness ---------------------------------------

  it('C1: the FIRST connect resumes from the start (-1); a reconnect resumes from the last seen event id', () => {
    vi.useFakeTimers();
    renderHook(() => useTableStream({ jobId: 'j1', projectId: 'p1' }));
    expect(FakeEventSource.instances).toHaveLength(1);
    // A fresh stream replays from the beginning.
    expect(resumeIdOf(lastES())).toBe('-1');

    // Real data arrives carrying SSE id 7 (the job event seq).
    act(() => lastES().emit('turn', { speaker: 'editor', seq: 1, state: 'start' }, 7));

    // The stream drops — the reconnect must resume AFTER id 7, not replay it.
    act(() => lastES().fail());
    act(() => vi.advanceTimersByTime(800));
    expect(FakeEventSource.instances).toHaveLength(2);
    expect(resumeIdOf(lastES())).toBe('7');
  });

  it('C2: a replayed turn/start (same seq) does NOT append a duplicate row', async () => {
    const { result } = renderHook(() => useTableStream({ jobId: 'j1', projectId: 'p1' }));
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'start' }, 1));
    expect(result.current.liveTurns).toHaveLength(1);
    // Same seq again (a replay after reconnect) — idempotent, no second row.
    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'start' }, 1));
    expect(result.current.liveTurns).toHaveLength(1);
  });

  it('C3: replayed events do NOT reset the reconnect budget (only genuinely-new ids do)', () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useTableStream({ jobId: 'j1', projectId: 'p1' }));

    // Establish the high-water id at 5.
    act(() => lastES().emit('turn', { speaker: 'editor', seq: 1, state: 'start' }, 5));

    // Four drops, each followed by a REPLAY of id 5 (id ≤ high-water → not new).
    // If replays reset the budget, connectionLost could never be reached.
    for (let i = 1; i <= 3; i += 1) {
      act(() => lastES().fail());
      act(() => vi.advanceTimersByTime(800 * i));
      act(() => lastES().emit('turn', { speaker: 'editor', seq: 1, state: 'start' }, 5));
    }
    expect(result.current.connectionLost).toBe(false);
    act(() => lastES().fail()); // 4th drop → over the bound.
    expect(result.current.connectionLost).toBe(true);
  });

  it('C4: status:failed finalizes any open live row (no immortal caret)', async () => {
    const { result } = renderHook(() => useTableStream({ jobId: 'j1', projectId: 'p1' }));
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'start' }, 1));
    act(() => es.emit('delta', { text: 'half a thou' }, 2));
    act(() => es.emit('status', { status: 'failed' }, 3));

    expect(result.current.failed).toBe(true);
    // The open row is frozen — done (so !done → not streaming) — the caret can't
    // live forever.
    expect(result.current.liveTurns[0].done).toBe(true);
  });

  it('C5: a reconcile miss keeps the streamed preview (no wrong-turn clobber)', async () => {
    // The persisted page comes back WITHOUT seq 2 (a different turn) — the old
    // `?? page[0]` fallback would overwrite the row with the wrong turn.
    listTableTurnsMock.mockResolvedValue([
      makePersisted({ seq: 99, speaker: 'writer', text: 'a completely different turn' }),
    ]);
    const { result } = renderHook(() => useTableStream({ jobId: 'j1', projectId: 'p1' }));
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'editor', seq: 2, state: 'start' }, 1));
    act(() => es.emit('delta', { text: 'the honest streamed preview' }, 2));
    act(() => es.emit('turn', { speaker: 'editor', seq: 2, state: 'end' }, 3));

    await waitFor(() => expect(result.current.liveTurns[0].done).toBe(true));
    expect(result.current.liveTurns[0].text).toBe('the honest streamed preview');
    expect(result.current.liveTurns[0].text).not.toContain('different turn');
  });

  it('C6: reset() clears liveTurns/failed/error/connectionLost and closes the stream', async () => {
    const { result } = renderHook(() => useTableStream({ jobId: 'j1', projectId: 'p1' }));
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));
    const es = lastES();

    act(() => es.emit('turn', { speaker: 'editor', seq: 1, state: 'start' }, 1));
    act(() => es.emit('status', { status: 'failed' }, 2));
    expect(result.current.failed).toBe(true);
    expect(result.current.liveTurns).toHaveLength(1);

    act(() => result.current.reset());
    expect(result.current.liveTurns).toEqual([]);
    expect(result.current.failed).toBe(false);
    expect(result.current.error).toBeNull();
    expect(result.current.connectionLost).toBe(false);
    expect(result.current.streaming).toBe(false);
    expect(es.closed).toBe(true);
  });
});
