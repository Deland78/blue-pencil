/** Decisions on slips and riff pitches. Part of the workspace API client; import from `./api`. */
import { JOB_TIMEOUT_MS, ManuscriptApiError, request } from './client';
import { type CanonDecisionState, type ProposalState, type RiffState, type TableTurn, tablePath } from './table';

// ---------------------------------------------------------------------------
// Table slips (GW3 Phase 3, "The Slips", Task 6) — the decision endpoints a
// proposal / append-proposal / fact / anchor slip wires its buttons to. Mirrors
// backend/app/routers/table.py exactly. Accept/decline apply a stored anchor
// (no model call → default ceiling); revise submits a regeneration JOB (waits
// on a model only to submit → job ceiling), so a superseded slip collapses and
// a fresh pending slip streams in on the returned `job_id`.
// ---------------------------------------------------------------------------

/**
 * Accept response: the updated proposal turn (state=applied), server-authoritative
 * (the AFTER-image — `applied_span`/`appended_ids` name what landed), plus the id
 * of the enrichment job the accept kicked off (fact/anchor extraction), or null
 * when nothing was enqueued. The desk polls `post_accept_job_id` so the resulting
 * fact/anchor slips appear without an unrelated interaction (review E).
 */
export interface AcceptProposalResult {
  turn: TableTurn;
  post_accept_job_id: string | null;
}
/** Revise response: a NEW author turn plus the regeneration `job_id` to stream. */
export interface ReviseProposalResult {
  turn: TableTurn;
  job_id: string;
}

function proposalPath(projectId: string, seq: number, suffix: string): string {
  return tablePath(projectId, `/turns/${encodeURIComponent(String(seq))}/proposal${suffix}`);
}

/**
 * Accept a span/append proposal: apply its STORED anchor to the manuscript and
 * flip the slip to `applied`. Returns the updated turn (its `applied_span` /
 * `appended_ids` name what landed). A 409 with `{ stale: true }` means the
 * anchor moved under the pending slip — the slip stays pending server-side and
 * the caller renders the "text has moved" state (see `isStaleProposalError`).
 */
export function acceptTableProposal(
  projectId: string,
  seq: number,
): Promise<AcceptProposalResult> {
  // Accept applies the stored anchor synchronously on the server (it may also
  // enqueue enrichment); wait on the JOB ceiling so a slow-but-succeeding apply
  // never false-times-out at the 15s default (review F).
  return request<AcceptProposalResult>(
    proposalPath(projectId, seq, '/accept'),
    { method: 'POST' },
    JOB_TIMEOUT_MS,
  );
}

/** Decline a proposal (single-decision): flips the slip to `declined`. */
export function declineTableProposal(
  projectId: string,
  seq: number,
): Promise<AcceptProposalResult> {
  return request<AcceptProposalResult>(proposalPath(projectId, seq, '/decline'), {
    method: 'POST',
  });
}

/**
 * Revise a proposal: submit a regeneration job with the writer's `feedback`.
 * The old slip becomes `superseded` and a new pending slip streams in on the
 * returned `job_id`. Waits on the job tier only to SUBMIT (the model runs async).
 */
export function reviseTableProposal(
  projectId: string,
  seq: number,
  feedback: string,
): Promise<ReviseProposalResult> {
  return request<ReviseProposalResult>(
    proposalPath(projectId, seq, '/revise'),
    { method: 'POST', body: JSON.stringify({ feedback }) },
    JOB_TIMEOUT_MS,
  );
}

/**
 * True when a caught error is the accept-stale 409: the anchor moved, so the
 * slip must render "the text has moved" (re-draft / dismiss) rather than an
 * error. The sanitized structured detail carries `stale: true` (same envelope
 * as the table's other structured 409s — read off `detailData`).
 */
export function isStaleProposalError(err: unknown): boolean {
  if (!(err instanceof ManuscriptApiError) || err.status !== 409) return false;
  const data = err.detailData as { stale?: unknown } | undefined;
  return Boolean(data && data.stale === true);
}

/**
 * The AUTHORITATIVE proposal state carried by an "already decided" 409 (detail
 * `{ message, state }`): the slip was decided out from under this client, so it
 * must SETTLE to the server's state (render its receipt) rather than error. Null
 * when the error isn't a state-bearing 409 (a stale 409 carries `stale`, not
 * `state` — handle that via `isStaleProposalError` first).
 */
export function proposalConflictState(err: unknown): ProposalState | null {
  if (!(err instanceof ManuscriptApiError) || err.status !== 409) return null;
  const s = (err.detailData as { state?: unknown } | undefined)?.state;
  return s === 'applied' || s === 'declined' || s === 'superseded' || s === 'pending' ? s : null;
}

/**
 * The AUTHORITATIVE fact/anchor status carried by a gate "already decided" 409
 * (detail `{ message, status }`): settle the slip from it (approved/rejected)
 * instead of erroring. Null when the error isn't a status-bearing 409.
 */
export function gateConflictStatus(err: unknown): CanonDecisionState | null {
  if (!(err instanceof ManuscriptApiError) || err.status !== 409) return null;
  const s = (err.detailData as { status?: unknown } | undefined)?.status;
  return s === 'approved' || s === 'rejected' || s === 'proposed' ? s : null;
}

// ---- table-scoped fact / anchor decisions ---------------------------------
// NAMED distinctly from the /canon/queue `approveFact`/`rejectFact` above — a
// fact/anchor SLIP decides the proposal from the transcript (mounted under
// /table), and the canon queue is a separate surface. 404 missing · 409 already
// decided (a single-decision state machine, like the canon queue).

/** The updated fact a table decision returns (shape owned by the backend). */
export interface TableFactResult {
  fact: unknown;
}
/** The updated anchor a table decision returns (shape owned by the backend). */
export interface TableAnchorResult {
  anchor: unknown;
}

/** A gate slip's kind + the decision it takes (the four endpoints collapse to one). */
export type TableGateKind = 'fact' | 'anchor';
export type TableGateAction = 'approve' | 'reject';

/**
 * The ONE decision helper behind the four fact/anchor gate endpoints
 * (`/facts|anchors/{id}/approve|reject`). A reject carries an optional reason;
 * approve sends no body. 404 missing · 409 already decided (settle the slip from
 * `detailData.status` — see `gateConflictStatus`). The named `approve*`/`reject*`
 * exports below are thin aliases so call sites stay expressive.
 */
function decideTableGate<T>(
  projectId: string,
  kind: TableGateKind,
  id: string,
  action: TableGateAction,
  reason?: string,
): Promise<T> {
  const seg = kind === 'fact' ? 'facts' : 'anchors';
  const init: RequestInit = { method: 'POST' };
  if (action === 'reject') init.body = JSON.stringify(reason === undefined ? {} : { reason });
  return request<T>(tablePath(projectId, `/${seg}/${encodeURIComponent(id)}/${action}`), init);
}

/** Approve a proposed-fact slip into the Canon Book. 404 missing · 409 decided. */
export function approveTableFact(projectId: string, factId: string): Promise<TableFactResult> {
  return decideTableGate<TableFactResult>(projectId, 'fact', factId, 'approve');
}

/** Reject a proposed-fact slip (optional reason). 404 missing · 409 decided. */
export function rejectTableFact(
  projectId: string,
  factId: string,
  reason?: string,
): Promise<TableFactResult> {
  return decideTableGate<TableFactResult>(projectId, 'fact', factId, 'reject', reason);
}

/** Approve a proposed voice-anchor slip. 404 missing · 409 decided. */
export function approveTableAnchor(
  projectId: string,
  anchorId: string,
): Promise<TableAnchorResult> {
  return decideTableGate<TableAnchorResult>(projectId, 'anchor', anchorId, 'approve');
}

/** Reject a proposed voice-anchor slip (optional reason). 404 missing · 409 decided. */
export function rejectTableAnchor(
  projectId: string,
  anchorId: string,
  reason?: string,
): Promise<TableAnchorResult> {
  return decideTableGate<TableAnchorResult>(projectId, 'anchor', anchorId, 'reject', reason);
}

// ---------------------------------------------------------------------------
// Riff pitch decisions + steer (GW3 Phase 4, "The Riff"). A pitch is a
// single-decision slip like a proposal; Take converts it into a normal Phase-3
// proposal generation job (the proposal then streams like any other). Steer is
// keyed on the RIFF ROOT (the author turn that carried request.mode === "riff").
// Mirrors backend/app/routers/table.py exactly. 409 conventions match proposals.
// ---------------------------------------------------------------------------

/** A steer only ever starts an idle continuation (`{job_id}`); while a turn is in
 *  flight the backend 409s (the old `{queued:true}` "picked up mid-riff" promise
 *  was unkeepable and is gone — Group C). The caller drives the continuation job;
 *  a 409 is caught and re-attaches to the running turn. */
export type SteerRiffResult = { job_id: string };

function pitchPath(projectId: string, seq: number, suffix: string): string {
  return tablePath(projectId, `/turns/${encodeURIComponent(String(seq))}/pitch${suffix}`);
}

/**
 * Take a pitch: convert it into a normal proposal generation job. Returns the
 * proposal job's id (or null if none was submitted) AND `turn_seq` — the seq of
 * the persisted Take turn, so a null `job_id` (the draft couldn't start) can arm
 * a stalled-retry banner via `/reply` on that turn (B2), never a dead end. The
 * resulting proposal slip streams like any Phase-3 proposal. 409 `{ message,
 * state? }` when the pitch is already decided or a turn is in flight (settle from
 * `pitchConflictState`). Waits on the job tier only to submit.
 */
export function takePitch(
  projectId: string,
  seq: number,
): Promise<{ job_id: string | null; turn_seq?: number | null }> {
  return request<{ job_id: string | null; turn_seq?: number | null }>(
    pitchPath(projectId, seq, '/take'),
    { method: 'POST' },
    JOB_TIMEOUT_MS,
  );
}

/**
 * Decline a pitch (single-decision): flips it to `declined`. Returns the decided
 * pitch turn (server-authoritative). 409 as above when already decided.
 */
export function declinePitch(projectId: string, seq: number): Promise<{ turn: TableTurn }> {
  return request<{ turn: TableTurn }>(pitchPath(projectId, seq, '/decline'), {
    method: 'POST',
  });
}

/**
 * Dismiss an INFORMATIONAL turn — an editor/writer chat leg or the editor's
 * letter (Phase 5, DM1). Atomically claims `payload.state="dismissed"` (409 if
 * already dismissed, 404 if the seq isn't a dismissable turn), then best-effort
 * resolves its ledger row, stores the optional reason, and fires a Haiku
 * categorize. Returns the dismissed turn (server-authoritative).
 */
export function dismissTableTurn(
  projectId: string,
  seq: number,
  reason?: string,
): Promise<{ turn: TableTurn }> {
  return request<{ turn: TableTurn }>(
    `/projects/${encodeURIComponent(projectId)}/table/turns/${seq}/dismiss`,
    { method: 'POST', body: JSON.stringify({ reason: reason ?? null }) },
  );
}

/**
 * Steer a riff (keyed on the riff ROOT seq): start a continuation segment when
 * the desk is idle — it supersedes the root's still-`pending` pitches and submits
 * a fresh continuation segment (`{job_id}`). While a turn is in flight the backend
 * 409s (Group C — the old mid-flight `{queued:true}` was an unkeepable promise);
 * the caller re-attaches to the running job. 404 when `seq` is not a riff root ·
 * 422 on text over 2000 chars. Waits on the job tier (it may submit a job).
 */
export function steerRiff(
  projectId: string,
  seq: number,
  text: string,
): Promise<SteerRiffResult> {
  return request<SteerRiffResult>(
    tablePath(projectId, `/turns/${encodeURIComponent(String(seq))}/riff/steer`),
    { method: 'POST', body: JSON.stringify({ text }) },
    JOB_TIMEOUT_MS,
  );
}

/**
 * The AUTHORITATIVE pitch state carried by an "already decided" / "in flight"
 * 409 (detail `{ message, state? }`): settle the slip from it (taken/declined/
 * superseded) rather than erroring on a lost race — the proposal-slip pattern.
 * Null when the error isn't a state-bearing 409.
 */
export function pitchConflictState(err: unknown): RiffState | null {
  if (!(err instanceof ManuscriptApiError) || err.status !== 409) return null;
  const s = (err.detailData as { state?: unknown } | undefined)?.state;
  return s === 'taken' || s === 'declined' || s === 'superseded' || s === 'pending' ? s : null;
}
