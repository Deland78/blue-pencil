/** The Desk transcript and its turns. Part of the workspace API client; import from `./api`. */
import type { Quote } from '../table/quotes';
import { JOB_TIMEOUT_MS, request } from './client';
import type { ContinuityReport } from './story';

// ---------------------------------------------------------------------------
// Table (the Desk transcript) — GW3 Phase 1, Task 7. The manuscript's
// conversation surface, mounted at `/projects/{project_id}/table`. Mirrors
// backend/app/models/table.py + routers/table.py exactly. This phase only the
// author appends (speaker=author, kind=text); the speaker/kind unions are the
// forward-stable shape editor/writer/system turns land in from Phase 2 on.
// ---------------------------------------------------------------------------

/** Who spoke a turn (backend TableTurn.speaker Literal). */
export type TableSpeaker = 'author' | 'editor' | 'writer' | 'system';
/**
 * A turn's kind (backend TableTurn.kind Literal). Phase-1 shipped text/divider;
 * Phase-3 ("The Slips") adds the typed paper-slip legs a persisted turn can
 * carry: a span `proposal`, an `append_proposal` (continue-from-here), a `fact`
 * or `anchor` awaiting a decision, and a `letter` (the CARD is Task 7 — Task 6
 * only plumbs the kind through so a letter turn renders a safe placeholder).
 */
export type TableTurnKind =
  | 'text'
  | 'divider'
  | 'proposal'
  | 'append_proposal'
  | 'fact'
  | 'anchor'
  | 'letter'
  // GW3 Phase 4 ("The Riff") — a nested Editor↔Writer exchange emitted into the
  // thread. `riff` is an informational leg turn (prose in `text`, no decision);
  // `riff_pitch` is a decideable slip (Take / Steer… / Decline).
  | 'riff'
  | 'riff_pitch'
  // GW 3.4 ("Canon Crosscheck") — a READ-ONLY result slip: the continuity gate
  // run scoped to ONE approved canon fact against the whole story. Posted whole
  // (never streams); nothing to decide. Its payload is `ContinuityTurnPayload`.
  | 'continuity';

/** A span/append proposal's lifecycle (backend proposal payload `state`). */
export type ProposalState = 'pending' | 'applied' | 'declined' | 'superseded';
/** A proposed fact/anchor's lifecycle (backend fact/anchor payload `state`). */
export type CanonDecisionState = 'proposed' | 'approved' | 'rejected';

/** The stored anchor a span proposal applied to (echoed back on accept). */
export interface AppliedSpan {
  block_id: string;
  start: number;
  end: number;
}

/**
 * A span-diff proposal's payload — the Writer's proposed edit to an existing
 * manuscript span. `matched_text` → `new_text` is the before/after the slip
 * word-diffs; offsets + `block_id` are the STORED anchor accept re-verifies.
 */
export interface ProposalPayload {
  label?: string;
  block_id?: string;
  start?: number;
  end?: number;
  matched_text?: string;
  new_text?: string;
  state?: ProposalState;
  reply_to?: number;
  decided_at?: string | null;
  applied_span?: AppliedSpan | null;
  superseded_by?: number | null;
  /** True when the anchor moved under a pending slip (accept 409 re-verify miss). */
  stale?: boolean;
}

/**
 * An append proposal's payload — the Writer's proposed NEW blocks to add after
 * the current draft (continue-from-here). Each `new_blocks` entry becomes one
 * added paragraph; `appended_ids` are the block ids created on accept.
 */
export interface AppendProposalPayload {
  label?: string;
  new_blocks?: string[];
  state?: ProposalState;
  reply_to?: number;
  decided_at?: string | null;
  appended_ids?: string[];
  superseded_by?: number | null;
}

/** A proposed-fact slip's payload (the fact prose rides on the turn's `text`). */
export interface FactPayload {
  fact_id?: string;
  state?: CanonDecisionState;
  decided_at?: string | null;
}

/** A proposed-anchor slip's payload (the anchor prose rides on the turn's `text`). */
export interface AnchorPayload {
  anchor_id?: string;
  state?: CanonDecisionState;
  decided_at?: string | null;
}

/**
 * A letter slip's payload. Written at turn creation so the delivery card renders
 * the hook + severity counts WITHOUT fetching the review (review G): the full
 * `getReview` fetch happens only on Expand. Legacy letter turns carry just
 * `review_id` — the card falls back to fetch-on-mount for those.
 */
export interface LetterPayload {
  review_id?: string;
  /** The letter's opening hook (first substantive paragraph). */
  hook?: string;
  /** Open-issue counts by severity, e.g. `{ must: 1, should: 2, could: 1 }`. */
  note_counts?: Record<string, number>;
}
/** A riff pitch's lifecycle (backend RiffPitchPayload `state`). A pitch is a
 *  single-decision slip: `taken` (converted to a proposal), `declined`, or
 *  `superseded` (a steer moved the riff on before it was decided). */
export type RiffState = 'pending' | 'taken' | 'declined' | 'superseded';

/**
 * An informational riff leg's payload (GW3 Phase 4). No decision rides on it —
 * the leg's prose is the turn's `text`. `reply_to` is the riff ROOT (the author
 * turn that carried `request.mode === "riff"`); `segment` increments on each
 * steer; `leg` is 1-based within a segment (1/3 = editor, 2/4 = writer).
 */
export interface RiffPayload {
  reply_to?: number;
  segment?: number;
  leg?: number;
}

/**
 * A riff pitch slip's payload (GW3 Phase 4). The pitch prose also rides on the
 * turn's `text`; `label` is its short title. On a Take the backend stamps
 * `proposal_seq` with the generated proposal turn's seq (the receipt's
 * "view proposal →" jump). All the pitches of one segment share a single
 * provider call → one ledger row (Binding 4).
 */
export interface RiffPitchPayload {
  label?: string;
  text?: string;
  reply_to?: number;
  segment?: number;
  state?: RiffState;
  decided_at?: string | null;
  /** Set on Take — the generated proposal turn's seq (receipt jump target). */
  proposal_seq?: number | null;
}

/** A canon crosscheck's outcome (backend ContinuityTurnPayload `outcome`).
 *  `conflicts`/`clean` = the gate ran; `skipped_short` (not enough story yet) /
 *  `skipped_gone` (the fact left canon before the run) = no provider call. */
export type ContinuityOutcome = 'conflicts' | 'clean' | 'skipped_short' | 'skipped_gone';

/**
 * A `continuity` slip's payload (GW 3.4 canon crosscheck). The one checked fact
 * (`fact_id` + its `fact_text`), the run's `outcome`, and the full
 * `ContinuityReport` (reusing the story-rail shape). Read-only — the slip renders
 * from this payload, never a fetch, and carries no decision.
 */
export interface ContinuityTurnPayload {
  fact_id: string;
  fact_text: string;
  outcome: ContinuityOutcome;
  report: ContinuityReport;
}

/** Who an author turn is addressed to (backend `addressed`); null = the room. */
export type TableAddressed = 'editor' | 'writer' | 'both';

/**
 * A quote as the transcript PERSISTS it: `block_id` (snake_case) is the source
 * fragment's identity. The frontend `Quote` (see table/quotes.ts) is mapped to
 * this at the API boundary — `blockId` for the manuscript, falling back to the
 * galley `pid`, so a galley fragment's identity survives the round-trip.
 */
export interface TableQuoteWire {
  doc: string;
  block_id: string | null;
  text: string;
}

/**
 * A citation the backend attaches to an AI turn (editor/writer) — the doc +
 * fragment the model grounded a claim in. Distinct from the author's `quotes`
 * (which the writer brought TO the table); citations flow the other way, from
 * the AI's persisted turn back to its supporting fragments. Only the persisted
 * turn carries them — the streamed deltas never do (Task 6 reconcile fetches
 * the persisted turn so the live row can pick them up).
 */
export interface TableCitation {
  doc: string;
  ref_id: string;
}

/** One persisted desk turn (backend TableTurn — `_id` served as `id`). */
export interface TableTurn {
  id: string;
  project_id: string;
  seq: number;
  speaker: TableSpeaker;
  kind: TableTurnKind;
  text: string;
  quotes: TableQuoteWire[];
  addressed: TableAddressed | null;
  created_at?: string;
  /** Present on AI turns (editor/writer) — the fragments the reply cited. */
  citations?: TableCitation[];
  /**
   * Free-form structured metadata a turn may carry. A FAILED reply leg persists
   * a durable `speaker: 'system'` turn with `payload: { error: true, reply_to:
   * <author_seq> }` — the table renders those as an in-thread error slip whose
   * Retry re-runs the reply for `reply_to` (never a new author turn).
   */
  payload?: Record<string, unknown>;
}

/**
 * A structured draft request rides on an author turn (Phase 3): `mode:"proposal"`
 * makes the Writer draft a span-diff slip against the quoted manuscript span;
 * `mode:"append"` makes it draft continue-from-here blocks. (The backend rejects
 * "revise" at this surface — a revise flows through the proposal `/revise` leg.)
 */
export interface TableTurnRequest {
  mode: 'proposal' | 'append' | 'riff';
}

/** The author-append body: text is required; quotes/addressed/request optional. */
export interface PostTableTurnBody {
  text: string;
  quotes?: Quote[];
  addressed?: TableAddressed | null;
  /** Phase 3: a structured draft request (proposal / append) the Writer answers. */
  request?: TableTurnRequest;
  /** GW3.5: the galley doc the writer is working in at send-time. Makes the
   *  persona context doc-aware (concept tab → full concept). Omitted → the
   *  backend defaults to manuscript. */
  contextDoc?: 'manuscript' | 'concept';
}

export function tablePath(projectId: string, suffix = ''): string {
  return `/projects/${encodeURIComponent(projectId)}/table${suffix}`;
}

/** Map a frontend `Quote` to the persisted snake_case shape (the ONE mapper —
 *  the table's optimistic row reuses it so it can't drift from the wire body). */
export function toWireQuote(q: Quote): TableQuoteWire {
  // The manuscript carries `blockId`; a galley doc carries `pid` and a null
  // `blockId`. Fold either into `block_id` so the fragment identity is not lost
  // (Phase 2's gotoCite reads it back).
  return { doc: q.doc, block_id: q.blockId ?? q.pid ?? null, text: q.text };
}

/** Build the author-append POST body (the ONE mapper — reused by turn/interject). */
function tableTurnPayload(body: PostTableTurnBody): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    text: body.text,
    quotes: (body.quotes ?? []).map(toWireQuote),
  };
  if (body.addressed !== undefined && body.addressed !== null) {
    payload.addressed = body.addressed;
  }
  // A structured request (Phase 3) is included only when present — a plain chat
  // turn omits it (extra fields 422 at this surface, so never send an empty one).
  if (body.request !== undefined) {
    payload.request = body.request;
  }
  // GW3.5: the active galley doc, when known, so the personas read doc-aware.
  if (body.contextDoc !== undefined) {
    payload.context_doc = body.contextDoc;
  }
  return payload;
}

/**
 * The POST /turns response (Phase 2): the STORED author turn PLUS the id of the
 * `table.turn` job that will stream the Editor/Writer reply — `job_id` is null
 * when the turn was addressed to no one (a note to the room), so nothing runs.
 */
export interface PostTableTurnResult {
  turn: TableTurn;
  job_id: string | null;
}

/**
 * Append the author's turn to the desk transcript; returns the STORED turn
 * (real id + atomic seq — the client reconciles its optimistic row against it)
 * plus the reply `job_id` to stream (or null when nobody was addressed). The
 * POST itself never waits on the model, so it keeps the default request ceiling.
 * 422 on blank text, >8 quotes, or a quote over 2000 chars.
 */
export function postTableTurn(
  projectId: string,
  body: PostTableTurnBody,
): Promise<PostTableTurnResult> {
  return request<PostTableTurnResult>(tablePath(projectId, '/turns'), {
    method: 'POST',
    body: JSON.stringify(tableTurnPayload(body)),
  });
}

/**
 * Re-run the Editor/Writer reply for an EXISTING author turn (identified by its
 * `seq`) — no new author turn is created. Drives the error-slip Retry after a
 * failed leg. Returns the new reply `job_id` to stream (or null when the submit
 * failed again). 404 unknown seq · 422 if the turn addressed no one · 503 on a
 * sanitized submit failure · 409 `{ message, job_id }` when a reply is already
 * running (re-attach to that job_id). Waits on the job tier only to submit.
 */
export function replyTableTurn(
  projectId: string,
  authorSeq: number,
): Promise<{ job_id: string | null }> {
  return request<{ job_id: string | null }>(
    tablePath(projectId, `/turns/${encodeURIComponent(String(authorSeq))}/reply`),
    { method: 'POST' },
    JOB_TIMEOUT_MS,
  );
}

/**
 * Persist an author turn WITHOUT running a reply job — the "interject" path
 * (drop a note onto the table while the room is mid-thought). Returns the bare
 * stored turn; no `job_id`, nothing streams. Same 422 rules as `postTableTurn`.
 */
export function interjectTableTurn(
  projectId: string,
  body: PostTableTurnBody,
): Promise<TableTurn> {
  return request<TableTurn>(tablePath(projectId, '/interject'), {
    method: 'POST',
    body: JSON.stringify(tableTurnPayload(body)),
  });
}

/**
 * Ask the Editor for a full read (Phase 3, "The Slips"). Kicks off a background
 * job that runs the review pipeline (streaming review deltas over the returned
 * `job_id` exactly like a normal review) and then appends a `letter` turn to the
 * transcript — its turn start/end SSE events carry `kind:"letter"`, so the same
 * `useTableStream` path that drives a reply drives this too. Returns the job to
 * stream + the created review's id. Mirrors `requestReview`'s job-tier ceiling.
 * 409 (`{ message, job_id }` OR a string detail) when a review/turn is already
 * running — the caller surfaces the server's message.
 */
export function requestLetter(
  projectId: string,
  basis: 'manuscript' | 'concept' = 'manuscript',
): Promise<{ job_id: string; review_id: string }> {
  return request(
    tablePath(projectId, '/letter'),
    { method: 'POST', body: JSON.stringify({ basis }) },
    JOB_TIMEOUT_MS,
  );
}

/**
 * The desk session's running spend: total dollars billed to this project's
 * table turns + how many PROVIDER calls were billed (`ai_calls` — a failed leg
 * still bills, so this counts calls, not turns). Drives the top-bar cost meter,
 * refreshed event-driven after each settled turn (never polled).
 */
export function getTableCost(
  projectId: string,
): Promise<{ total_usd: number; ai_calls: number }> {
  return request<{ total_usd: number; ai_calls: number }>(tablePath(projectId, '/cost'));
}

/**
 * Format a dollar figure for display — the ONE money formatter, shared by the
 * top-bar CostMeter and the Studio LedgerPanel so their precision can't drift.
 * Four decimals (sub-cent AI spend is meaningful); a non-finite value reads as
 * an em-dash so a "no data yet" state never fabricates a figure.
 */
export function fmtUsd(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v) ? `$${v.toFixed(4)}` : '—';
}

/** Server-side page size for the transcript paging loop (backend clamps 1..500). */
export const TABLE_PAGE_LIMIT = 200;
/** Bound on the paging loop against a pathological server that never shortens. */
export const MAX_TABLE_PAGES = 50;

/**
 * One page of the desk transcript in ascending seq order — only turns with
 * `seq > afterSeq` (the rehydration cursor), at most `limit`. Empty list for a
 * project with no turns — never 404.
 */
export function listTableTurns(
  projectId: string,
  afterSeq = 0,
  limit?: number,
): Promise<TableTurn[]> {
  const query = new URLSearchParams({ after_seq: String(afterSeq) });
  if (limit !== undefined) query.append('limit', String(limit));
  return request<TableTurn[]>(tablePath(projectId, `/turns?${query}`));
}

/**
 * The FULL desk transcript, paged. The list endpoint caps a page at 200 turns,
 * so a transcript longer than that needs successive `after_seq` requests until a
 * page comes back shorter than the limit (the last page). Bounded by
 * MAX_TABLE_PAGES so a server that never shortens a page can't spin forever.
 */
export async function listAllTableTurns(projectId: string): Promise<TableTurn[]> {
  const all: TableTurn[] = [];
  let afterSeq = 0;
  for (let page = 0; page < MAX_TABLE_PAGES; page += 1) {
    const batch = await listTableTurns(projectId, afterSeq, TABLE_PAGE_LIMIT);
    all.push(...batch);
    // A short page (or an empty one) is the tail — nothing more to fetch.
    if (batch.length < TABLE_PAGE_LIMIT) break;
    afterSeq = batch[batch.length - 1].seq;
  }
  return all;
}

/**
 * HARD-clear the table conversation (GW3.6 slice 3). Permanently deletes the
 * project's table turns; the manuscript, canon, concept, and trace ledger are
 * untouched. 409 while a turn/letter job is in flight. Returns the deleted count.
 */
export function clearTableTurns(projectId: string): Promise<{ deleted: number }> {
  return request<{ deleted: number }>(tablePath(projectId, '/turns'), {
    method: 'DELETE',
  });
}
