import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

import { listAllTableTurns, type TableTurn } from './api';

/** Build `count` ascending author turns starting at `startSeq`. */
function makeTurns(startSeq: number, count: number): TableTurn[] {
  return Array.from({ length: count }, (_, i) => ({
    id: `t${startSeq + i}`,
    project_id: 'p1',
    seq: startSeq + i,
    speaker: 'author' as const,
    kind: 'text' as const,
    text: `line ${startSeq + i}`,
    quotes: [],
    addressed: null,
  }));
}

describe('listAllTableTurns — pages the full transcript', () => {
  const afterSeqs: number[] = [];
  const limits: (string | null)[] = [];

  beforeEach(() => {
    afterSeqs.length = 0;
    limits.length = 0;
    // A 250-turn backend served in two pages: 200 (seq 1..200) then 50 (201..250).
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const params = new URL(url).searchParams;
        const after = Number(params.get('after_seq'));
        afterSeqs.push(after);
        limits.push(params.get('limit'));
        const batch = after === 0 ? makeTurns(1, 200) : makeTurns(201, 50);
        return { ok: true, json: async () => batch } as Response;
      }),
    );
  });

  afterEach(() => vi.unstubAllGlobals());

  it('follows after_seq until a short page and concatenates every turn', async () => {
    const all = await listAllTableTurns('p1');

    // The concatenated result is the whole 250-turn transcript, in order.
    expect(all).toHaveLength(250);
    expect(all[0].seq).toBe(1);
    expect(all[249].seq).toBe(250);

    // Exactly two requests: the first from seq 0, the second from the last seq
    // of page one (200) — the paging cursor advanced correctly.
    expect(afterSeqs).toEqual([0, 200]);
    // Each page requested the 200-turn limit.
    expect(limits).toEqual(['200', '200']);
  });

  it('stops after one request when the first page is already short', async () => {
    vi.unstubAllGlobals();
    const fetchMock = vi.fn(async () => ({ ok: true, json: async () => makeTurns(1, 3) }) as Response);
    vi.stubGlobal('fetch', fetchMock);
    const all = await listAllTableTurns('p1');
    expect(all).toHaveLength(3);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
