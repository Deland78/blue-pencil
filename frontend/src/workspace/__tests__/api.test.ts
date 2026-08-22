/**
 * Task 5 — workspace API client. Thin typed wrapper over the manuscript
 * endpoints. `fetch` is mocked; each test asserts method + URL + body.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import {
  API_BASE,
  ManuscriptApiError,
  getManuscript,
  saveBlocks,
  createSnapshot,
  snapshotBeforeReplaceAll,
  listVersions,
  getVersion,
  diffVersions,
  restoreVersion,
  requestReview,
  listReviews,
  getReview,
  extractCanonFromText,
  dismissIssue,
  generateFix,
  acceptFix,
  rejectFix,
  getRule,
  postTableTurn,
  interjectTableTurn,
  replyTableTurn,
  requestLetter,
  getTableCost,
  listTableTurns,
  addBeat,
  insertBeatAfter,
  patchBeat,
  reorderBeats,
  type Block,
} from '../api';

const PID = 'proj123';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Pull [url, init] from the single recorded fetch call. */
function lastCall(): [string, RequestInit] {
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [url, init] = fetchMock.mock.calls[0];
  return [url as string, (init ?? {}) as RequestInit];
}

describe('api client hits expected endpoints', () => {
  it('getManuscript -> GET /manuscript', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'm1', blocks: [] }));
    await getManuscript(PID);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/manuscript`);
    expect(init.method ?? 'GET').toBe('GET');
  });

  it('saveBlocks -> PUT /manuscript with {blocks}', async () => {
    const blocks: Block[] = [{ id: 'b1', type: 'paragraph', origin: 'writer', text: 'hi' }];
    fetchMock.mockResolvedValue(jsonResponse({ id: 'm1', blocks }));
    await saveBlocks(PID, blocks);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/manuscript`);
    expect(init.method).toBe('PUT');
    expect(JSON.parse(init.body as string)).toEqual({ blocks });
  });

  it('createSnapshot -> POST /docs/manuscript/snapshot with {name}', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'v1', number: 1 }));
    await createSnapshot(PID, 'relay scene added');
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/manuscript/snapshot`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ name: 'relay scene added' });
  });

  it('createSnapshot without a name still POSTs a JSON body', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'v2', number: 2 }));
    await createSnapshot(PID);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/manuscript/snapshot`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({});
  });

  it("createSnapshot with doc: 'concept' -> POST /docs/concept/snapshot", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'v1', number: 1 }));
    await createSnapshot(PID, 'n', 'concept');
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/concept/snapshot`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ name: 'n' });
  });

  it('snapshotBeforeReplaceAll -> POST /docs/manuscript/snapshot with {reason}', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'v2', number: 2 }));
    await snapshotBeforeReplaceAll(PID);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/manuscript/snapshot`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ reason: 'replace_all' });
  });

  it("snapshotBeforeReplaceAll with doc: 'concept' -> POST /docs/concept/snapshot", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'v2', number: 2 }));
    await snapshotBeforeReplaceAll(PID, 'concept');
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/concept/snapshot`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ reason: 'replace_all' });
  });

  it('listVersions -> GET /docs/manuscript/versions', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await listVersions(PID);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/manuscript/versions`);
    expect(init.method ?? 'GET').toBe('GET');
  });

  it("listVersions with doc: 'concept' -> GET /docs/concept/versions", async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await listVersions(PID, 'concept');
    expect(lastCall()[0]).toBe(`${API_BASE}/projects/${PID}/docs/concept/versions`);
  });

  it('getVersion -> GET /docs/manuscript/versions/{number}', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'v3', number: 3, blocks: [] }));
    await getVersion(PID, 3);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/manuscript/versions/3`);
    expect(init.method ?? 'GET').toBe('GET');
  });

  it("getVersion with doc: 'concept' -> GET /docs/concept/versions/3", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'v3', number: 3, blocks: [] }));
    await getVersion(PID, 3, 'concept');
    expect(lastCall()[0]).toBe(`${API_BASE}/projects/${PID}/docs/concept/versions/3`);
  });

  it('diffVersions -> GET /docs/manuscript/diff?from_n&to_n', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await diffVersions(PID, 1, 4);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/manuscript/diff?from_n=1&to_n=4`);
    expect(init.method ?? 'GET').toBe('GET');
  });

  it("diffVersions with doc: 'concept' -> GET /docs/concept/diff?from_n&to_n", async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await diffVersions(PID, 1, 4, 'concept');
    expect(lastCall()[0]).toBe(`${API_BASE}/projects/${PID}/docs/concept/diff?from_n=1&to_n=4`);
  });

  it('restoreVersion -> POST /docs/manuscript/restore with {number}', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'm1', blocks: [] }));
    await restoreVersion(PID, 2);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/manuscript/restore`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ number: 2 });
  });

  it("restoreVersion with doc: 'concept' -> POST /docs/concept/restore with {number}", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'm1', blocks: [] }));
    await restoreVersion(PID, 2, 'concept');
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/docs/concept/restore`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ number: 2 });
  });

  it('sends Content-Type: application/json on writes', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'm1', blocks: [] }));
    await saveBlocks(PID, []);
    const [, init] = lastCall();
    const headers = new Headers(init.headers);
    expect(headers.get('Content-Type')).toBe('application/json');
  });
});

describe('error handling', () => {
  it('throws ManuscriptApiError with status + server detail on non-2xx', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'invalid block shape: boom' }, 422));
    await expect(saveBlocks(PID, [])).rejects.toMatchObject({
      name: 'ManuscriptApiError',
      status: 422,
      detail: 'invalid block shape: boom',
    });
    await expect(saveBlocks(PID, [])).rejects.toBeInstanceOf(ManuscriptApiError);
  });

  it('throws ManuscriptApiError even when the error body is not JSON', async () => {
    fetchMock.mockResolvedValue(new Response('gateway down', { status: 502 }));
    await expect(getManuscript(PID)).rejects.toMatchObject({
      name: 'ManuscriptApiError',
      status: 502,
    });
  });

  it('wraps a network-level fetch rejection as ManuscriptApiError with status 0', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(getManuscript(PID)).rejects.toBeInstanceOf(ManuscriptApiError);
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(getManuscript(PID)).rejects.toMatchObject({
      name: 'ManuscriptApiError',
      status: 0,
    });
  });
});

describe('request timeouts', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('api_requests_abort_after_timeout', async () => {
    vi.useFakeTimers();
    // A backend that never responds: the mock only settles when its request is
    // aborted (exactly what the real fetch does on an AbortController.abort()).
    fetchMock.mockImplementation(
      (_url: string, init?: RequestInit) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () =>
            reject(new DOMException('The operation was aborted.', 'AbortError')),
          );
        }),
    );

    const pending = getManuscript(PID);
    // Attach the rejection expectation before advancing so nothing is unhandled.
    const assertion = expect(pending).rejects.toMatchObject({
      name: 'ManuscriptApiError',
      status: 0,
      detail: 'The request timed out — is the backend running?',
    });
    // Cross the 15s default ceiling → the controller aborts → status-0 timeout.
    await vi.advanceTimersByTimeAsync(15_000);
    await assertion;
  });
});

describe('review + rule endpoints', () => {
  it('review_endpoints_hit_expected_urls', async () => {
    const RID = 'rev1';
    const IID = 'iss1';
    const base = `${API_BASE}/projects/${PID}/reviews`;

    const cases: Array<{
      run: () => Promise<unknown>;
      url: string;
      method: string;
      body?: unknown;
    }> = [
      { run: () => requestReview(PID, 'letter'), url: base, method: 'POST', body: { depth: 'letter' } },
      { run: () => listReviews(PID), url: base, method: 'GET' },
      { run: () => getReview(PID, RID), url: `${base}/${RID}`, method: 'GET' },
      {
        run: () => dismissIssue(PID, RID, IID, 'not for me'),
        url: `${base}/${RID}/issues/${IID}/dismiss`,
        method: 'POST',
        body: { reason: 'not for me' },
      },
      {
        run: () => dismissIssue(PID, RID, IID),
        url: `${base}/${RID}/issues/${IID}/dismiss`,
        method: 'POST',
        body: {},
      },
      {
        run: () => generateFix(PID, RID, IID, { auto_apply: true }),
        url: `${base}/${RID}/issues/${IID}/fix`,
        method: 'POST',
        body: { auto_apply: true },
      },
      {
        run: () => generateFix(PID, RID, IID),
        url: `${base}/${RID}/issues/${IID}/fix`,
        method: 'POST',
        body: { auto_apply: false },
      },
      {
        run: () => acceptFix(PID, RID, IID),
        url: `${base}/${RID}/issues/${IID}/fix/accept`,
        method: 'POST',
      },
      {
        run: () => rejectFix(PID, RID, IID),
        url: `${base}/${RID}/issues/${IID}/fix/reject`,
        method: 'POST',
      },
      { run: () => getRule('rule99'), url: `${API_BASE}/rules/rule99`, method: 'GET' },
    ];

    for (const c of cases) {
      fetchMock.mockReset();
      fetchMock.mockResolvedValue(jsonResponse({}));
      await c.run();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(url).toBe(c.url);
      expect(init.method ?? 'GET').toBe(c.method);
      if (c.body !== undefined) {
        expect(JSON.parse(init.body as string)).toEqual(c.body);
      }
    }
  });
});

describe('table (desk transcript) endpoints', () => {
  it('postTableTurn -> POST /table/turns, mapping frontend quotes to snake_case', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 't1', seq: 1, speaker: 'author' }));
    await postTableTurn(PID, {
      text: 'is this working?',
      quotes: [
        // manuscript source: blockId holds the id
        { doc: 'manuscript', blockId: 'b7', text: 'the kill switch' },
        // galley source: blockId null, pid holds the id — mapped into block_id
        { doc: 'letter', blockId: null, pid: 'p3', text: 'this scene drags' },
      ],
      addressed: 'writer',
    });
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/table/turns`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      text: 'is this working?',
      quotes: [
        { doc: 'manuscript', block_id: 'b7', text: 'the kill switch' },
        { doc: 'letter', block_id: 'p3', text: 'this scene drags' },
      ],
      addressed: 'writer',
    });
  });

  it('postTableTurn omits quotes/addressed cleanly when none are given', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 't2', seq: 2, speaker: 'author' }));
    await postTableTurn(PID, { text: 'just a line' });
    const [, init] = lastCall();
    expect(JSON.parse(init.body as string)).toEqual({ text: 'just a line', quotes: [] });
  });

  it('postTableTurn includes a structured `request` leg when given (Phase 3)', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ turn: { id: 't3', seq: 3 }, job_id: 'j-fix' }));
    await postTableTurn(PID, {
      text: 'Show me the fix.',
      addressed: 'writer',
      request: { mode: 'proposal' },
    });
    const [, init] = lastCall();
    expect(JSON.parse(init.body as string)).toEqual({
      text: 'Show me the fix.',
      quotes: [],
      addressed: 'writer',
      request: { mode: 'proposal' },
    });
  });

  it('requestLetter -> POST /table/letter, returns { job_id, review_id }', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ job_id: 'letter-9', review_id: 'rev-9' }));
    const result = await requestLetter(PID);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/table/letter`);
    expect(init.method).toBe('POST');
    expect(result).toEqual({ job_id: 'letter-9', review_id: 'rev-9' });
  });

  it('listTableTurns -> GET /table/turns?after_seq=N', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await listTableTurns(PID, 5);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/table/turns?after_seq=5`);
    expect(init.method ?? 'GET').toBe('GET');
  });

  it('listTableTurns defaults after_seq to 0', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]));
    await listTableTurns(PID);
    const [url] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/table/turns?after_seq=0`);
  });

  it('postTableTurn returns { turn, job_id } (Phase-2 shape)', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ turn: { id: 't1', seq: 1, speaker: 'author' }, job_id: 'job-9' }),
    );
    const result = await postTableTurn(PID, { text: 'hi' });
    expect(result.job_id).toBe('job-9');
    expect(result.turn.id).toBe('t1');
  });

  it('replyTableTurn -> POST /table/turns/{seq}/reply, returns { job_id }', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ job_id: 'job-42' }));
    const result = await replyTableTurn(PID, 7);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/table/turns/7/reply`);
    expect(init.method).toBe('POST');
    expect(result.job_id).toBe('job-42');
  });

  it('replyTableTurn surfaces a null job_id (submit failed after re-queue)', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ job_id: null }));
    expect((await replyTableTurn(PID, 3)).job_id).toBeNull();
  });

  it('a 409 preserves the structured detail (message + job_id) for re-attach', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ detail: { message: 'a reply is already running', job_id: 'job-live' } }, 409),
    );
    await expect(replyTableTurn(PID, 5)).rejects.toMatchObject({
      name: 'ManuscriptApiError',
      status: 409,
      detailData: { message: 'a reply is already running', job_id: 'job-live' },
    });
  });

  it('interjectTableTurn -> POST /table/interject (persist only, no job)', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 't2', seq: 2, speaker: 'author' }));
    await interjectTableTurn(PID, { text: 'a note to the room', addressed: 'both' });
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/table/interject`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      text: 'a note to the room',
      quotes: [],
      addressed: 'both',
    });
  });

  it('getTableCost -> GET /table/cost', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ total_usd: 0.0413, ai_calls: 3 }));
    const cost = await getTableCost(PID);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/${PID}/table/cost`);
    expect(init.method ?? 'GET').toBe('GET');
    expect(cost).toEqual({ total_usd: 0.0413, ai_calls: 3 });
  });
});

describe('canon extract-from-text endpoint (GW3 P6 #1 pull-facts)', () => {
  it('extractCanonFromText -> POST /canon/extract with snake_case body, resolves { job_id }', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ job_id: 'job-x' }));
    const result = await extractCanonFromText('p1', {
      text: 'x',
      source: 'concept',
      sourceRef: 'c1',
    });
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/p1/canon/extract`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({
      text: 'x',
      source: 'concept',
      source_ref: 'c1',
    });
    expect(result).toEqual({ job_id: 'job-x' });
  });
});

describe('outline beat endpoints (GW3.5) — the wire shapes A2 depends on', () => {
  it("addBeat -> POST /story/beats with {title, kind}, NO after_id", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'b1', title: 'T', kind: 'scene' }));
    await addBeat('p1', { title: 'T', kind: 'scene' });
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/p1/story/beats`);
    expect(init.method).toBe('POST');
    const body = JSON.parse(init.body as string);
    expect(body).toEqual({ title: 'T', kind: 'scene' });
    expect('after_id' in body).toBe(false);
  });

  it("insertBeatAfter -> POST /story/beats with after_id in the body (returns Beat[])", async () => {
    fetchMock.mockResolvedValue(jsonResponse([{ id: 'b1' }, { id: 'new' }]));
    await insertBeatAfter('p1', 'anchor-1', { title: 'T', kind: 'beat' });
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/p1/story/beats`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ title: 'T', kind: 'beat', after_id: 'anchor-1' });
  });

  it("patchBeat -> PATCH /story/beats/{id} passing kind through", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: 'b1', kind: 'scene' }));
    await patchBeat('p1', 'b1', { kind: 'scene' });
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/p1/story/beats/b1`);
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(init.body as string)).toEqual({ kind: 'scene' });
  });

  it("reorderBeats -> POST /story/beats/reorder with {ordered_ids}", async () => {
    fetchMock.mockResolvedValue(jsonResponse([{ id: 'b' }, { id: 'a' }]));
    await reorderBeats('p1', ['b', 'a']);
    const [url, init] = lastCall();
    expect(url).toBe(`${API_BASE}/projects/p1/story/beats/reorder`);
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body as string)).toEqual({ ordered_ids: ['b', 'a'] });
  });
});
