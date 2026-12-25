/** The Canon Book. Part of the workspace API client; import from `./api`. */
import { JOB_TIMEOUT_MS, request } from './client';

// ---------------------------------------------------------------------------
// Canon (Story Bible 2.0) — browse / review queue / ask-the-canon.
// Mirrors backend/app/models/canon.py + backend/app/routers/canon.py exactly.
// The canon surface is mounted at `/projects/{project_id}/canon`.
// ---------------------------------------------------------------------------

/** Fact weight (backend Importance enum). */
export type CanonImportance = 'critical' | 'normal' | 'minor';

/** One approved fact as the browse view carries it — prose `text` only. */
export interface CanonFactBrief {
  id: string;
  text: string;
  importance?: CanonImportance | null;
  /** True from this scene/chapter onward (null = from the beginning). */
  effective_from?: number | null;
}

/** Approved facts grouped by entity (backend list_facts_grouped_by_entity). */
export interface CanonEntityGroup {
  entity_slug?: string | null;
  entity_name?: string | null;
  entity_type: string;
  facts: CanonFactBrief[];
}

/** The browse payload: grouped facts + a total approved count for the header. */
export interface CanonBrowse {
  groups: CanonEntityGroup[];
  approved_count: number;
}

/** Where a proposed fact came from (backend FactSource). */
export interface CanonSource {
  kind: string;
  ref?: string;
  quote?: string;
}

/**
 * The resolved identity of a proposed fact's dedupe hint (backend
 * _resolve_dedupe_hint). Its `entity_name` can differ from the proposed fact's
 * own entity — the queue UI must show WHOSE fact the hint points at.
 */
export interface DedupeHintFact {
  fact_id: string;
  entity_name?: string | null;
  entity_type?: string | null;
  text: string;
}

/** A proposed fact awaiting a decision (backend get_queue item). */
export interface QueuedFact {
  id: string;
  project_id: string;
  entity_type: string;
  entity_name?: string | null;
  entity_slug?: string | null;
  text: string;
  importance?: CanonImportance | null;
  /** False when the model's supporting quote wasn't found verbatim in source. */
  quote_verified: boolean;
  effective_from?: number | null;
  source?: CanonSource | null;
  supersedes?: string | null;
  dedupe_hint?: string | null;
  dedupe_hint_fact?: DedupeHintFact | null;
  /** Set when this edit supersedes a target that can no longer be approved. */
  blocked_reason?: string | null;
}

/** Ask-the-canon answer (backend CanonAnswer). `in_canon:false` => honest miss. */
export interface CanonAnswer {
  answer: string;
  cited_fact_ids: string[];
  in_canon: boolean;
}

function canonPath(projectId: string, suffix = ''): string {
  return `/projects/${encodeURIComponent(projectId)}/canon${suffix}`;
}

/** Approved canon grouped by entity (prose only), with an approved count. */
export function browseCanon(projectId: string): Promise<CanonBrowse> {
  return request<CanonBrowse>(canonPath(projectId));
}

/** The review queue: proposed facts, each enriched with hint + block reason. */
export function getCanonQueue(projectId: string): Promise<{ items: QueuedFact[] }> {
  return request<{ items: QueuedFact[] }>(canonPath(projectId, '/queue'));
}

/** Approve a proposed fact into canon. 404 missing · 409 already decided. */
export function approveFact(projectId: string, factId: string): Promise<unknown> {
  return request(canonPath(projectId, `/queue/${encodeURIComponent(factId)}/approve`), {
    method: 'POST',
  });
}

/** Reject a proposed fact (optional reason). 404 missing · 409 already decided. */
export function rejectFact(
  projectId: string,
  factId: string,
  reason?: string,
): Promise<unknown> {
  return request(canonPath(projectId, `/queue/${encodeURIComponent(factId)}/reject`), {
    method: 'POST',
    body: JSON.stringify(reason === undefined ? {} : { reason }),
  });
}

/**
 * Edit-then-repropose: creates a new superseding proposal. 409 closed-history ·
 * 422 blank text.
 */
export function editFact(
  projectId: string,
  factId: string,
  body: { text: string; entity_name?: string; importance?: string },
): Promise<unknown> {
  return request(canonPath(projectId, `/queue/${encodeURIComponent(factId)}/edit`), {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

// --- writer-held CRUD on APPROVED canon (GW 3.4) ---------------------------
// NAMED distinctly from the /canon/queue `approveFact`/`editFact` above: those
// decide AI *proposals*; these are the writer's own create / edit / retire on
// facts already in canon (no queue, no AI). All under `/canon/facts/...`.

/** Body for POST /canon/facts — a writer-typed fact (born-approved). */
export interface CreateCanonFactBody {
  text: string;
  entity_type: string;
  entity_name?: string;
  importance?: CanonImportance;
  effective_from?: number;
}

/** Body for PUT /canon/facts/{id} — one-step supersede+approve. No `entity_type`
 *  (an edit never re-types the entity; that would be a different fact). */
export interface UpdateCanonFactBody {
  text: string;
  entity_name?: string;
  importance?: CanonImportance;
  effective_from?: number;
}

/** POST /canon/facts response: the stored fact + a resolved, NON-BLOCKING hint. */
export interface CreatedCanonFact {
  id: string;
  dedupe_hint_fact?: DedupeHintFact | null;
}

/**
 * Add a writer-typed fact to canon, born-APPROVED (no AI, no queue). 201 → the
 * stored fact plus a NON-BLOCKING `dedupe_hint_fact` when a similar approved
 * fact exists (the writer decides — it never blocks). 422 on blank / JSON-blob
 * text or a bad `entity_type` / `importance`.
 */
export function createCanonFact(
  projectId: string,
  body: CreateCanonFactBody,
): Promise<CreatedCanonFact> {
  return request<CreatedCanonFact>(canonPath(projectId, '/facts'), {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

/**
 * Edit an APPROVED fact in one writer step (supersede + auto-approve underneath).
 * 404 missing / cross-project · 409 closed-history, still-proposed, or a lost
 * supersede race (the 409's human `detail` points the writer at the review
 * queue) · 422 blank text.
 */
export function updateCanonFact(
  projectId: string,
  factId: string,
  body: UpdateCanonFactBody,
): Promise<unknown> {
  return request(canonPath(projectId, `/facts/${encodeURIComponent(factId)}`), {
    method: 'PUT',
    body: JSON.stringify(body),
  });
}

/** Retire an APPROVED fact (no hard delete). 404 missing · 409 already {status}. */
export function retireCanonFact(projectId: string, factId: string): Promise<unknown> {
  return request(canonPath(projectId, `/facts/${encodeURIComponent(factId)}/retire`), {
    method: 'POST',
  });
}

/**
 * Crosscheck one APPROVED fact against the whole story (GW 3.4). Fires a
 * background `canon.crosscheck` job (no body); the result lands at the desk as a
 * read-only `continuity` slip. Returns the job id to WATCH so the slip lands
 * promptly. 404 unknown / cross-project fact. 409 `{ message, job_id }` when a
 * crosscheck is already running — a plain notice; the caller shows the message
 * and NEVER re-attaches its watch to the returned job id (Fable pin §4.3). Uses
 * the job-tier timeout (mirrors `extractCanonFromText`'s job-submit shape).
 */
export function crosscheckCanonFact(
  projectId: string,
  factId: string,
): Promise<{ job_id: string | null }> {
  return request<{ job_id: string | null }>(
    canonPath(projectId, `/facts/${encodeURIComponent(factId)}/crosscheck`),
    { method: 'POST' },
    JOB_TIMEOUT_MS,
  );
}

/**
 * Ask a question answered strictly from approved canon (billed Haiku; slower —
 * so it uses the job-tier timeout). 422 blank · 502 upstream failure.
 */
export function askCanon(
  projectId: string,
  question: string,
  sceneCeiling?: number,
): Promise<CanonAnswer> {
  const body: Record<string, unknown> = { question };
  if (sceneCeiling !== undefined) body.scene_ceiling = sceneCeiling;
  return request<CanonAnswer>(
    canonPath(projectId, '/ask'),
    { method: 'POST', body: JSON.stringify(body) },
    JOB_TIMEOUT_MS,
  );
}
