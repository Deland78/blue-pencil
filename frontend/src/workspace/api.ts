/**
 * Workspace API client (Phase 1, Task 5).
 *
 * A thin, typed wrapper over the manuscript HTTP surface mounted at
 * `/projects/{project_id}/manuscript` (see backend/app/routers/documents.py).
 * One function per endpoint, JSON in / JSON out. No retry or caching logic —
 * Task 7 owns the UX around failures. LOCAL_MODE means there is no auth
 * header/token anymore.
 */
import type { Block, Origin } from './blocks';
import type { Quote } from './table/quotes';

export type { Block, BlockType, Origin } from './blocks';

/** Backend base URL (matches src/api.ts). */
export const API_BASE = 'http://127.0.0.1:8000';

// ---------------------------------------------------------------------------
// Response shapes (mirror backend/app/models/document.py exactly)
// ---------------------------------------------------------------------------

export interface Manuscript {
  id: string;
  project_id: string;
  kind: 'manuscript';
  blocks: Block[];
  version_count: number;
  word_count: number;
  updated_at: string;
}

export type VersionKind = 'manual' | 'restore' | 'import' | 'auto';

/** A version list entry — blocks are excluded from the list endpoint. */
export interface VersionSummary {
  id: string;
  document_id: string;
  project_id: string;
  number: number;
  name: string;
  kind: VersionKind;
  word_count: number;
  created_at: string;
}

/** A single version, with its blocks included. */
export interface DocVersion extends VersionSummary {
  blocks: Block[];
}

export interface DiffOp {
  op: 'same' | 'del' | 'add';
  text: string;
  origin: Origin;
}

// ---------------------------------------------------------------------------
// Error type
// ---------------------------------------------------------------------------

/**
 * The user-facing message shown when the backend gives us nothing human to say
 * (a non-2xx with no JSON `detail`). The numeric status still rides on the
 * error object (`.status`) for debugging — it just never lands in `.message`,
 * so a raw "status 500" can't leak into a rail's UI (FDD §2.1: "never a raw
 * HTTP string").
 */
export const GENERIC_ERROR_MESSAGE =
  'Something went wrong talking to the server. Please try again.';

/**
 * Thrown on any non-2xx response; carries the HTTP status + server `detail`.
 * Network-level failures (fetch rejection: server down, DNS, CORS) are wrapped
 * too, with `status: 0` — callers handle exactly one error type.
 */
export class ManuscriptApiError extends Error {
  readonly status: number;
  readonly detail?: string;
  /**
   * The RAW server `detail` when it is a structured object rather than a plain
   * string — some endpoints (e.g. the table 409 "a reply is already running")
   * return `detail: { message, job_id }`. Callers that need to re-attach read
   * `job_id` off this; it never lands in `.message` (no raw payload leak).
   */
  readonly detailData?: unknown;

  constructor(status: number, detail?: string, detailData?: unknown) {
    // Prefer a string message; fall back to a structured detail's `.message`.
    const structuredMessage =
      detailData && typeof detailData === 'object' && detailData !== null &&
      typeof (detailData as { message?: unknown }).message === 'string'
        ? (detailData as { message: string }).message
        : undefined;
    super(detail ?? structuredMessage ?? GENERIC_ERROR_MESSAGE);
    this.name = 'ManuscriptApiError';
    this.status = status;
    this.detail = detail;
    this.detailData = detailData;
  }
}

/**
 * The one human-readable line to show for any thrown error (shared by the new
 * galley/shell surfaces). A ManuscriptApiError surfaces its server `detail`
 * (falling back to its message — which already names a timeout / network cause
 * for status-0 failures); anything else falls back to the supplied copy. Never
 * leaks a raw HTTP status string (FDD §2.1).
 */
export function errText(err: unknown, fallback: string = GENERIC_ERROR_MESSAGE): string {
  if (err instanceof ManuscriptApiError) return err.detail ?? err.message;
  return fallback;
}

// ---------------------------------------------------------------------------
// Fetch helper
// ---------------------------------------------------------------------------

/**
 * Default request ceiling. Long enough that a healthy local backend never
 * trips it, short enough that a dead backend surfaces a clear message instead
 * of a spinner that hangs forever.
 */
const DEFAULT_TIMEOUT_MS = 15_000;
/**
 * Ceiling for requests that kick off (or synchronously drive) an AI job: a
 * review request, a fix draft, and the discuss round-trip all wait on a model.
 */
const JOB_TIMEOUT_MS = 60_000;

const TIMEOUT_MESSAGE = 'The request timed out — is the backend running?';

async function request<T>(
  path: string,
  options: RequestInit = {},
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<T> {
  // Abort the fetch if it outlives the ceiling; a timeout is reported as the
  // same status-0 ManuscriptApiError callers already handle, with a message
  // that names the likely cause.
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...options,
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        ...options.headers,
      },
    });
  } catch (err) {
    if (controller.signal.aborted) {
      throw new ManuscriptApiError(0, TIMEOUT_MESSAGE);
    }
    // Network-level failure (no HTTP response at all) — status 0.
    throw new ManuscriptApiError(0, err instanceof Error ? err.message : 'Network error');
  } finally {
    clearTimeout(timer);
  }

  if (!response.ok) {
    let detail: string | undefined;
    let detailData: unknown;
    try {
      const body = await response.json();
      if (typeof body?.detail === 'string') detail = body.detail;
      else if (body?.detail != null) detailData = body.detail;
    } catch {
      detail = undefined;
    }
    throw new ManuscriptApiError(response.status, detail, detailData);
  }

  return response.json() as Promise<T>;
}

function manuscriptPath(projectId: string, suffix = ''): string {
  return `/projects/${encodeURIComponent(projectId)}/manuscript${suffix}`;
}

/** The two versioned docs (spec §4). The History rail threads this to scope its
 *  version list/diff/restore calls. */
export type DocKind = 'manuscript' | 'concept';

/** Path builder for the generic version surface `/projects/{pid}/docs/{kind}`. */
function docPath(projectId: string, doc: DocKind, suffix = ''): string {
  return `/projects/${encodeURIComponent(projectId)}/docs/${doc}${suffix}`;
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

/** Get (or lazily create) the project's manuscript. */
export function getManuscript(projectId: string): Promise<Manuscript> {
  return request<Manuscript>(manuscriptPath(projectId));
}

/**
 * Autosave: replace the manuscript's blocks.
 *
 * `expectedUpdatedAt` (frozen-contract addendum, Phase 4 J8 — additive +
 * optional) is the `updated_at` last read from the doc, echoed UNMODIFIED; a
 * mismatch is a 409 ("manuscript changed under you") instead of a silent
 * clobber of blocks that landed in between (an expand job's ai_draft section).
 * Omitted → the historical unconditional PUT.
 */
export function saveBlocks(
  projectId: string,
  blocks: Block[],
  expectedUpdatedAt?: string,
): Promise<Manuscript> {
  const body: Record<string, unknown> = { blocks };
  if (expectedUpdatedAt !== undefined) body.expected_updated_at = expectedUpdatedAt;
  return request<Manuscript>(manuscriptPath(projectId), {
    method: 'PUT',
    body: JSON.stringify(body),
  });
}

/**
 * Rebase local edits over a freshly-refetched server doc after a stale-save
 * 409 (shared by the concept rail and the manuscript editor). The server's
 * block order wins — it may carry a just-appended AI section that MUST
 * survive; the local text edits are re-applied by id (writer text sacred),
 * and any local-only blocks (freshly typed) are appended. Nothing is dropped.
 */
export function rebaseBlocks<T extends { id: string }>(server: T[], local: T[]): T[] {
  const localById = new Map(local.map((b) => [b.id, b]));
  const serverIds = new Set(server.map((b) => b.id));
  const merged = server.map((b) => localById.get(b.id) ?? b);
  const appended = local.filter((b) => !serverIds.has(b.id));
  return [...merged, ...appended];
}

/**
 * Snapshot the current blocks into a new version (optional name).
 * The backend returns the full version record, blocks included.
 */
export function createSnapshot(
  projectId: string,
  name?: string,
  doc: DocKind = 'manuscript',
): Promise<DocVersion> {
  const body = name === undefined ? {} : { name };
  return request<DocVersion>(docPath(projectId, doc, '/snapshot'), {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

/**
 * Snapshot the manuscript BEFORE a destructive replace-all (GW3 Phase 4, DM4).
 * The backend tags this `kind=auto, auto_reason="replace_all"` and prunes it in
 * its own retention pool (keep 10), so a replace-all storm can't crowd out
 * manual history. The manuscript search awaits this and ABORTS the replace if it
 * rejects — a replace-all never runs without a restore point behind it.
 */
export function snapshotBeforeReplaceAll(
  projectId: string,
  doc: DocKind = 'manuscript',
): Promise<DocVersion> {
  return request<DocVersion>(docPath(projectId, doc, '/snapshot'), {
    method: 'POST',
    body: JSON.stringify({ reason: 'replace_all' }),
  });
}

/** List versions, newest first (blocks excluded). */
export function listVersions(
  projectId: string,
  doc: DocKind = 'manuscript',
): Promise<VersionSummary[]> {
  return request<VersionSummary[]>(docPath(projectId, doc, '/versions'));
}

/** Fetch a single version with its blocks. */
export function getVersion(
  projectId: string,
  number: number,
  doc: DocKind = 'manuscript',
): Promise<DocVersion> {
  return request<DocVersion>(docPath(projectId, doc, `/versions/${number}`));
}

/** Block-level diff between two versions. */
export function diffVersions(
  projectId: string,
  fromN: number,
  toN: number,
  doc: DocKind = 'manuscript',
): Promise<DiffOp[]> {
  const query = new URLSearchParams({ from_n: String(fromN), to_n: String(toN) });
  return request<DiffOp[]>(docPath(projectId, doc, `/diff?${query}`));
}

/**
 * What the restore POST returns for EITHER kind — only the fields the restore
 * path consumes. A concept response carries more (beats, source_session_ids —
 * structurally fine); `version_count` stays OPTIONAL because legacy concept
 * docs lack the field until their first snapshot (PR-1a review pin) — any
 * future read must default it (`?? 0`).
 */
export interface RestoredDoc {
  id: string;
  project_id: string;
  kind: DocKind;
  blocks: Block[];
  word_count: number;
  updated_at: string;
  version_count?: number;
}

/** Restore an older version as a new version; returns the updated doc. */
export function restoreVersion(
  projectId: string,
  number: number,
  doc: DocKind = 'manuscript',
): Promise<RestoredDoc> {
  return request<RestoredDoc>(docPath(projectId, doc, '/restore'), {
    method: 'POST',
    body: JSON.stringify({ number }),
  });
}

/**
 * Queue a canon-extraction job over a writer-selected passage (GW3 P6 #1
 * pull-facts) or a concept section (#2 commit-section). Returns the job id — the
 * proposed facts surface at the desk as fact slips (Job Tray shows the job).
 * `source` concept→CONCEPT, manuscript→DRAFT; `sourceRef` names the block/pid.
 */
export function extractCanonFromText(
  projectId: string,
  args: { text: string; source: 'concept' | 'manuscript'; sourceRef: string },
): Promise<{ job_id: string | null }> {
  return request<{ job_id: string | null }>(
    `/projects/${encodeURIComponent(projectId)}/canon/extract`,
    {
      method: 'POST',
      body: JSON.stringify({
        text: args.text,
        source: args.source,
        source_ref: args.sourceRef,
      }),
    },
  );
}

// ---------------------------------------------------------------------------
// Projects (Library) — the shell reads the existing /projects surface
// ---------------------------------------------------------------------------

/**
 * The project fields the Library + Workspace shell actually reads. The backend
 * returns the full Project document; we only type what we render and treat
 * everything as optional so a sparse/legacy document never crashes the shell.
 */
export interface ProjectMeta {
  id: string;
  title?: string;
  story_type?: string;
  genre?: string[];
  description?: string;
  chapters?: Array<{ content?: string }>;
  total_word_count_min?: number;
  total_word_count_max?: number;
  created_at?: string;
  updated_at?: string;
  /** GW3.6 slice 4 (list endpoint only): live manuscript word count. */
  word_count?: number;
  /** GW3.6 slice 4: newest of the manuscript/concept edit stamps (ISO). */
  last_edited_at?: string;
}

/** List all projects (LOCAL_MODE: no auth header). Newest handling is left to the caller. */
export function listProjects(): Promise<ProjectMeta[]> {
  return request<ProjectMeta[]>('/projects');
}

/**
 * The minimal-but-valid create body the backend `/projects` POST accepts. Any
 * sparser body 422s (title/genre/audience/word-count bounds are all required),
 * so the Library's "start a fresh draft" scratch action posts this exact shape.
 */
export interface ProjectCreateBody {
  title: string;
  genre: string[];
  target_audience: string;
  description: string;
  story_type: string;
  total_word_count_min: number;
  total_word_count_max: number;
}

/**
 * Create a project (LOCAL_MODE: no auth header — the implicit local user owns
 * it). Returns the new project's meta; the caller routes to it. 422 on an
 * invalid body.
 */
export function createProject(body: ProjectCreateBody): Promise<ProjectMeta> {
  // Trailing slash on purpose: the backend route is POST /projects/ ; posting to
  // /projects returns a 307 redirect, and relying on fetch to replay a POST body
  // across a redirect is fragile (proxies/credentials). Hit the route directly.
  return request<ProjectMeta>('/projects/', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

/** Fetch a single project's document (used for the workspace header). */
export function getProjectMeta(projectId: string): Promise<ProjectMeta> {
  return request<ProjectMeta>(`/projects/${encodeURIComponent(projectId)}`);
}

/** GW 3.8 PR2: rename a story (title only) via the narrow PATCH. 422 blank title,
 *  404 unknown/not-owner. Returns the updated project meta. */
export function renameProject(projectId: string, title: string): Promise<ProjectMeta> {
  return request<ProjectMeta>(`/projects/${encodeURIComponent(projectId)}`, {
    method: 'PATCH',
    body: JSON.stringify({ title }),
  });
}

// ---------------------------------------------------------------------------
// Per-story snapshot sync (GW 3.7 PR2) — export a `.gwstory` file / import one.
// Mirrors backend/app/routers/documents.py sync_router (mounted at /documents).
// ---------------------------------------------------------------------------

/** The outcome of an import (backend import_story return, spec §6.4). */
export interface ImportStoryResult {
  action: 'version_added' | 'no_change' | 'story_created';
  project_id: string;
  version_number?: number;
  word_count?: number;
}

/**
 * Export a story's manuscript to a `.gwstory` file and trigger its download.
 * Reads the attachment filename from the response's Content-Disposition (falls
 * back to a project-scoped name). Throws a {@link ManuscriptApiError} on a non-2xx
 * (404 when the story/manuscript is absent) so the caller can toast it.
 */
export async function exportStory(projectId: string): Promise<void> {
  const resp = await fetch(
    `${API_BASE}/documents/${encodeURIComponent(projectId)}/export`,
  );
  if (!resp.ok) {
    let detail: string | undefined;
    try {
      const body = await resp.json();
      if (typeof body?.detail === 'string') detail = body.detail;
    } catch {
      detail = undefined;
    }
    throw new ManuscriptApiError(resp.status, detail);
  }
  const disposition = resp.headers.get('Content-Disposition') ?? '';
  const match = /filename="?([^"]+?)"?(?:;|$)/.exec(disposition);
  const filename = match ? match[1] : `story-${projectId}.gwstory`;

  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

/**
 * Import a parsed `.gwstory` object. Returns the action taken; a bad
 * format/version/size or invalid block is a 422 whose `detail` is a readable
 * message (surfaced via {@link ManuscriptApiError}). Adds no AI call.
 */
export function importStory(fileJson: unknown): Promise<ImportStoryResult> {
  return request<ImportStoryResult>('/documents/import', {
    method: 'POST',
    body: JSON.stringify(fileJson),
  });
}

// ---------------------------------------------------------------------------
// Jobs — list + SSE event tail (no polling; see JobTray)
// ---------------------------------------------------------------------------

export type JobStatus = 'queued' | 'running' | 'done' | 'failed' | 'canceled';

/** Terminal job states — once reached, the SSE stream ends. */
export const TERMINAL_JOB_STATES: readonly JobStatus[] = ['done', 'failed', 'canceled'];

/**
 * Discriminator on a failed job's `error` marking it an orphan — a row a server
 * restart left non-terminal, reaped to `failed` at boot. The tray auto-clears
 * these ghosts (no worker to retry, no writer action). LOCKSTEP with the backend
 * `ORPHANED_ERROR_PREFIX` in backend/app/services/job_service.py — never reword
 * one without the other.
 */
export const ORPHANED_ERROR_PREFIX = 'orphaned:';

/** A background job record (mirrors backend/app/services/job_service.py). */
export interface Job {
  id: string;
  type: string;
  project_id: string | null;
  status: JobStatus;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  error?: string | null;
  /** The writer asked for a cancel; the worker has not stopped yet. */
  cancel_requested?: boolean;
  params?: Record<string, unknown>;
  /** The target's return value, once terminal (e.g. a story.expand ExpandResult). */
  result?: unknown;
}

/** Server-side narrowing for the jobs list (all optional; backend contract). */
export interface ListJobsOptions {
  /** Match a single job type, e.g. `story.expand`. */
  jobType?: string;
  /** Match a single status, e.g. `done`. */
  status?: string;
  /** Cap the number of rows returned (newest first). */
  limit?: number;
}

/**
 * List this project's jobs, newest first. Optional server-side filters narrow
 * by type/status and cap the count — a doc that only needs the newest done
 * expand (ContinuityDoc) fetches one row instead of the whole history. Callers
 * still sort/filter defensively client-side in case the backend ignores them.
 */
export function listJobs(projectId: string, options: ListJobsOptions = {}): Promise<Job[]> {
  const qs = new URLSearchParams({ project_id: projectId });
  if (options.jobType) qs.append('type', options.jobType);
  if (options.status) qs.append('status', options.status);
  if (options.limit !== undefined) qs.append('limit', String(options.limit));
  return request<Job[]>(`/jobs?${qs}`);
}

/** One-shot snapshot of a single job (used to reconcile after an SSE drop). */
export function getJob(jobId: string): Promise<Job> {
  return request<Job>(`/jobs/${encodeURIComponent(jobId)}`);
}

/**
 * Ask a running job to stop. Resolves with the row as it stands: usually still
 * `running` (the worker stops at its next check, announced on the event stream),
 * or already terminal if the job finished first.
 */
export function cancelJob(jobId: string): Promise<Job> {
  return request<Job>(`/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
}

/**
 * Absolute URL for a job's SSE event stream. `EventSource` replays persisted
 * events after `lastEventId` (default -1 = from the start), then tails live
 * events until the job reaches a terminal state and the server closes.
 */
export function jobEventsUrl(jobId: string, lastEventId = -1): string {
  return `${API_BASE}/jobs/${encodeURIComponent(jobId)}/events?last_event_id=${lastEventId}`;
}

// ---------------------------------------------------------------------------
// Reviews — editorial passes, issues, fixes (mirror backend/app/routers/reviews.py
// + backend/app/models/review.py exactly)
// ---------------------------------------------------------------------------

/** Issue severity (backend Severity enum). */
export type IssueSeverity = 'must' | 'should' | 'could' | 'strength';
/** Issue lifecycle state (backend IssueState enum). */
export type IssueState = 'open' | 'applied' | 'dismissed';

/** Where an anchored issue binds into a block (backend IssueAnchor). */
export interface IssueAnchor {
  block_id: string;
  start: number;
  end: number;
  matched_text: string;
}

/**
 * A drafted-but-unapplied fix stored on an issue. Offsets + matched_text are
 * the STORED anchor (never client-supplied); accept re-verifies against them.
 */
export interface PendingFix {
  block_id: string;
  start: number;
  end: number;
  matched_text: string;
  new_text: string;
  job_id?: string;
  ledger_entry_id?: string;
}

/**
 * One turn of an issue discussion. `role` is who spoke; `kind: 'error'` marks
 * an honest, visible failure turn the editor writes when the provider call
 * failed (never a silent empty reply).
 */
export interface ThreadTurn {
  role: 'writer' | 'editor';
  text: string;
  kind?: string;
}

/** A single editorial note (backend ReviewIssue). */
export interface Issue {
  id: string;
  review_id: string;
  project_id: string;
  severity: IssueSeverity;
  dimension: string;
  summary: string;
  quote: string;
  anchor?: IssueAnchor | null;
  proposed_fix?: string | null;
  pending_fix?: PendingFix | null;
  rule_ids: string[];
  state: IssueState;
  dismiss_reason?: string | null;
  thread: ThreadTurn[];
  created_at?: string;
  // Voice-drift dimension only (dimension === 'voice_drift'): the nearest
  // approved anchor's text, for the "this reads AI-generic" vs. "this sounds
  // like you" contrast pairing (FDD §2.8). Null/absent on every other
  // dimension — IssueCard renders the pairing ONLY when `contrast` is present.
  contrast?: string | null;
  contrast_anchor_id?: string | null;
}

/** A scorecard row (backend ScoreEntry). */
export interface ScoreEntry {
  dimension: string;
  score: number;
  anchor_sentence: string;
  move_up: string;
  rule_ids: string[];
}

/** A review list entry (backend list_reviews shape). */
export interface ReviewSummary {
  id: string;
  created_at?: string;
  /** Null when the read ran on the concept (no manuscript version, Task 8 c1). */
  version_number: number | null;
  status: string;
  depth: string;
  severity_counts: Record<string, number>;
}

/**
 * What the AI knew when the review ran (backend Review.context, persisted at
 * review start by V2, served by V5). Optional — pre-Phase-5 reviews have none.
 */
export interface ReviewContext {
  voice_anchor_ids: string[];
  rule_ids: string[];
}

/** A full review with its issues split anchored/general (backend get_review). */
export interface ReviewDetail {
  id: string;
  project_id: string;
  /** Null when the read ran on the concept, not a manuscript version (Task 8 c1). */
  version_number: number | null;
  /** Which document the read ran over. Absent on pre-Task-8 reviews (⇒ manuscript). */
  basis?: 'manuscript' | 'concept';
  depth: string;
  persona?: string;
  letter_md: string;
  scorecard: ScoreEntry[];
  status: string;
  job_id: string;
  created_at?: string;
  anchored: Issue[];
  general_notes: Issue[];
  /** The anchors + rules injected into this review (V7b renders it). */
  context?: ReviewContext;
}

/** The editorial rule text + metadata behind a cited rule id (backend get_rule). */
export interface Rule {
  id: string;
  rule?: string;
  rule_text?: string;
  [key: string]: unknown;
}

function reviewsPath(projectId: string, suffix = ''): string {
  return `/projects/${encodeURIComponent(projectId)}/reviews${suffix}`;
}

function issuePath(projectId: string, reviewId: string, issueId: string, suffix = ''): string {
  return reviewsPath(
    projectId,
    `/${encodeURIComponent(reviewId)}/issues/${encodeURIComponent(issueId)}${suffix}`,
  );
}

/** Request an editorial review — a background job. Returns its job + review ids. */
export function requestReview(
  projectId: string,
  depth: string,
): Promise<{ job_id: string; review_id: string }> {
  return request(
    reviewsPath(projectId),
    { method: 'POST', body: JSON.stringify({ depth }) },
    JOB_TIMEOUT_MS,
  );
}

/** List this project's reviews, newest first. */
export function listReviews(projectId: string): Promise<ReviewSummary[]> {
  return request<ReviewSummary[]>(reviewsPath(projectId));
}

/** Fetch one review with its issues grouped anchored/general. */
export function getReview(projectId: string, reviewId: string): Promise<ReviewDetail> {
  return request<ReviewDetail>(reviewsPath(projectId, `/${encodeURIComponent(reviewId)}`));
}

/** Dismiss an issue (optional reason). Returns the updated issue. */
export function dismissIssue(
  projectId: string,
  reviewId: string,
  issueId: string,
  reason?: string,
): Promise<Issue> {
  return request<Issue>(issuePath(projectId, reviewId, issueId, '/dismiss'), {
    method: 'POST',
    body: JSON.stringify(reason === undefined ? {} : { reason }),
  });
}

/** Draft a fix for an issue — a background job. `auto_apply` needs AI-owned text. */
export function generateFix(
  projectId: string,
  reviewId: string,
  issueId: string,
  options: { auto_apply?: boolean } = {},
): Promise<{ job_id: string }> {
  return request(
    issuePath(projectId, reviewId, issueId, '/fix'),
    { method: 'POST', body: JSON.stringify({ auto_apply: options.auto_apply ?? false }) },
    JOB_TIMEOUT_MS,
  );
}

/** Accept an issue's drafted fix; returns the updated manuscript. */
export function acceptFix(
  projectId: string,
  reviewId: string,
  issueId: string,
): Promise<Manuscript> {
  return request<Manuscript>(issuePath(projectId, reviewId, issueId, '/fix/accept'), {
    method: 'POST',
  });
}

/** Reject an issue's drafted fix; returns the updated issue. */
export function rejectFix(
  projectId: string,
  reviewId: string,
  issueId: string,
): Promise<Issue> {
  return request<Issue>(issuePath(projectId, reviewId, issueId, '/fix/reject'), {
    method: 'POST',
  });
}

/** Fetch one editorial rule's exact text + metadata by id. */
export function getRule(ruleId: string): Promise<Rule> {
  return request<Rule>(`/rules/${encodeURIComponent(ruleId)}`);
}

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

// ---------------------------------------------------------------------------
// Story rail (Phase 4) — the crystallized concept document + beats + expand.
// Mirrors backend/app/models/story.py + backend/app/routers/story.py exactly.
// Mounted at `/projects/{project_id}/story`.
// ---------------------------------------------------------------------------

/** A concept block reuses the manuscript Block and carries AI attribution. */
export interface ConceptBlock extends Block {
  /** The crystallize/expand job that authored an AI block (null once claimed). */
  job_id?: string | null;
}

/** Advisory beat status (backend BeatStatus — no transition rules, FDD §2.4). */
export type BeatStatus = 'idea' | 'drafted' | 'done';

/** Outline two-level kind (backend Beat.kind, GW3.5). Legacy rows default 'beat'. */
export type BeatKind = 'scene' | 'beat';

/** One story beat / outline entry (backend Beat). */
export interface Beat {
  id: string;
  title: string;
  summary: string;
  status: BeatStatus;
  order: number;
  kind: BeatKind;
  expanded_job_ids: string[];
}

/**
 * The crystallized concept document (backend ConceptDoc). `updated_at` doubles
 * as the staleness token — echo it back UNMODIFIED on every block save.
 */
export interface ConceptDoc {
  id: string;
  project_id: string;
  kind: 'concept';
  blocks: ConceptBlock[];
  beats: Beat[];
  source_session_ids: string[];
  word_count: number;
  updated_at: string;
}

/** One contradiction the continuity verifier found (backend ContinuityFlag). */
export interface ContinuityFlag {
  fact_id: string;
  fact_text: string;
  draft_quote: string;
  explanation: string;
  severity: string;
}

/**
 * The continuity gate's report (backend ContinuityReport). `flags` (still open
 * after repair) and `repairs_applied` (fixed) are DISJOINT; `ambiguous` is the
 * writer's call.
 */
export interface ContinuityReport {
  facts_checked: number;
  flags: ContinuityFlag[];
  repairs_applied: string[];
  ambiguous: ContinuityFlag[];
}

/** The persisted result of a `story.expand` job (backend story_expand §1.3). */
export interface ExpandResult {
  beat_id: string;
  block_ids: string[];
  draft_pre_gate: string;
  text: string;
  continuity: ContinuityReport;
  context: {
    canon_fact_ids: string[];
    voice_anchor_ids: string[];
    beat_id: string;
  };
}

function storyPath(projectId: string, suffix = ''): string {
  return `/projects/${encodeURIComponent(projectId)}/story${suffix}`;
}

/** The concept doc (idempotently created server-side). */
export function getConcept(projectId: string): Promise<ConceptDoc> {
  return request<ConceptDoc>(storyPath(projectId, '/concept'));
}

/**
 * A BlockNote block, stored/loaded opaquely (GW 3.8). The outline is planning
 * scaffolding — the backend persists the whole document JSON verbatim, so the
 * client never needs to model individual block shapes.
 */
export type OutlineBlock = Record<string, unknown>;

/** The stored BlockNote outline blocks ([] for a fresh-start project). */
export function getOutline(projectId: string): Promise<OutlineBlock[]> {
  return request<{ blocks: OutlineBlock[] }>(storyPath(projectId, '/outline'))
    .then((d) => d.blocks);
}

/** Whole-document outline autosave (last-write-wins). Echoes the saved blocks. */
export function saveOutline(
  projectId: string,
  blocks: OutlineBlock[],
): Promise<OutlineBlock[]> {
  return request<{ blocks: OutlineBlock[] }>(storyPath(projectId, '/outline'), {
    method: 'PUT',
    body: JSON.stringify({ blocks }),
  }).then((d) => d.blocks);
}

/**
 * Autosave concept blocks. `expectedUpdatedAt` MUST be the `updated_at` last
 * read from the doc, echoed UNMODIFIED — a mismatch is a 409 ("concept changed
 * under you — reload"). The response carries the NEXT token.
 */
export function saveConceptBlocks(
  projectId: string,
  blocks: ConceptBlock[],
  expectedUpdatedAt: string,
): Promise<ConceptDoc> {
  return request<ConceptDoc>(storyPath(projectId, '/concept/blocks'), {
    method: 'PUT',
    body: JSON.stringify({ blocks, expected_updated_at: expectedUpdatedAt }),
  });
}

/** Append a beat (title required); returns the new beat. 422 blank title. */
export function addBeat(
  projectId: string,
  fields: { title: string; summary?: string; kind?: BeatKind },
): Promise<Beat> {
  return request<Beat>(storyPath(projectId, '/beats'), {
    method: 'POST',
    body: JSON.stringify(fields),
  });
}

/**
 * Insert a beat immediately AFTER `afterId`; the whole list is renumbered, so the
 * backend returns the FULL order-sorted list (the client replaces state wholesale).
 * 404 if the anchor id is unknown (the client's view is stale).
 */
export function insertBeatAfter(
  projectId: string,
  afterId: string,
  fields: { title: string; summary?: string; kind?: BeatKind },
): Promise<Beat[]> {
  return request<Beat[]>(storyPath(projectId, '/beats'), {
    method: 'POST',
    body: JSON.stringify({ ...fields, after_id: afterId }),
  });
}

/** Edit a beat's title/summary/status/order/kind. 404 unknown beat. */
export function patchBeat(
  projectId: string,
  beatId: string,
  fields: {
    title?: string; summary?: string; status?: BeatStatus;
    order?: number; kind?: BeatKind;
  },
): Promise<Beat> {
  return request<Beat>(storyPath(projectId, `/beats/${encodeURIComponent(beatId)}`), {
    method: 'PATCH',
    body: JSON.stringify(fields),
  });
}

/** Reorder beats to match `orderedIds`. 409 on an id-set mismatch (stale view). */
export function reorderBeats(projectId: string, orderedIds: string[]): Promise<Beat[]> {
  return request<Beat[]>(storyPath(projectId, '/beats/reorder'), {
    method: 'POST',
    body: JSON.stringify({ ordered_ids: orderedIds }),
  });
}

/** Delete a beat. 404 unknown. */
export function deleteBeat(projectId: string, beatId: string): Promise<{ deleted: boolean; beat_id: string }> {
  return request(storyPath(projectId, `/beats/${encodeURIComponent(beatId)}`), {
    method: 'DELETE',
  });
}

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

function tablePath(projectId: string, suffix = ''): string {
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

// ---------------------------------------------------------------------------
// A void-returning request twin — the calibration DELETE endpoints answer 204
// with no body, so `request`'s trailing `response.json()` would throw on the
// empty stream. Same timeout + error contract as `request`, minus the parse.
// ---------------------------------------------------------------------------
async function requestVoid(
  path: string,
  options: RequestInit = {},
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<void> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...options,
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', ...options.headers },
    });
  } catch (err) {
    if (controller.signal.aborted) throw new ManuscriptApiError(0, TIMEOUT_MESSAGE);
    throw new ManuscriptApiError(0, err instanceof Error ? err.message : 'Network error');
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    let detail: string | undefined;
    let detailData: unknown;
    try {
      const body = await response.json();
      if (typeof body?.detail === 'string') detail = body.detail;
      else if (body?.detail != null) detailData = body.detail;
    } catch {
      detail = undefined;
    }
    throw new ManuscriptApiError(response.status, detail, detailData);
  }
}

// ===========================================================================
// Studio (Phase 5, Task V8 — voice-studio plan §5). A GLOBAL surface at
// `/studio`, not project-scoped: model routing, the AI-call ledger, and the
// per-rule lifetime counters. Mirrors backend/app/routers/studio.py exactly.
// ===========================================================================

// ---- Models panel (DM3) ---------------------------------------------------

/** The storable provider aliases the panel offers (backend _VALID_ALIASES).
 * Phase 5 adds `fable` (Binding 8). */
export type ModelAlias = 'opus' | 'sonnet' | 'haiku' | 'fable';
/** Reasoning effort — the SDK's output_config.effort enum (backend Effort).
 * Phase 5 adds `xhigh`; effort is nullable (a haiku route carries none, Binding 7). */
export type RouteEffort = 'low' | 'medium' | 'high' | 'xhigh';

/** The editorial role a workflow plays in the pen-holding loop (GW 3.2 Task 5).
 * `both` = writer+editor; `system` = pipeline/plumbing (canon, continuity). */
export type WorkflowRole = 'editor' | 'writer' | 'both' | 'system';

/** Advisory per-row metadata the backend serves on `GET /studio/models` (Task 5):
 * a plain-language description + the recommended model/effort for cost·quality,
 * and the workflow's editorial role. Advisory only — the UI never forces it. */
export interface WorkflowMeta {
  description: string;
  recommended_model: ModelAlias;
  recommended_effort: RouteEffort | null;
  role: WorkflowRole;
}

/** One routable workflow's effective route (default merged with any override).
 * `effort` is null on a haiku route (Binding 7). `meta` is the advisory row
 * info (Task 5); absent/null on rows the backend has no metadata for. */
export interface ModelRoute {
  model: ModelAlias;
  effort: RouteEffort | null;
  is_override: boolean;
  meta?: WorkflowMeta | null;
}

/** A read-only "managed" row — policy the gate/pipeline owns in code (§4.1). */
export interface ManagedWorkflow {
  workflow: string;
  description: string;
  meta?: WorkflowMeta | null;
}

/** `GET/PUT /studio/models` payload. `routes` is keyed by workflow id. */
export interface StudioModels {
  routes: Record<string, ModelRoute>;
  managed: ManagedWorkflow[];
}

/** The single-row shape `reset` returns (NOT the full {routes,managed}). */
export interface ResetRouteResult {
  workflow: string;
  model: ModelAlias;
  effort: RouteEffort | null;
  is_override: false;
}

/** The effective model route table + the read-only managed rows. */
export function getStudioModels(): Promise<StudioModels> {
  return request<StudioModels>('/studio/models');
}

/**
 * Persist one or more route overrides; returns the whole refreshed table. A
 * managed/unknown workflow or a non-alias model → 422; a bad effort is a 422 at
 * request parse (the body enum). The panel never offers an invalid option, so a
 * 422 here means a stale view — surfaced as a translated error, not a crash.
 */
export function putStudioModels(
  overrides: Record<string, { model: ModelAlias; effort: RouteEffort | null }>,
): Promise<StudioModels> {
  return request<StudioModels>('/studio/models', {
    method: 'PUT',
    body: JSON.stringify({ overrides }),
  });
}

/** Clear one workflow's override back to its code default (idempotent 200). */
export function resetStudioModel(workflow: string): Promise<ResetRouteResult> {
  return request<ResetRouteResult>(
    `/studio/models/reset/${encodeURIComponent(workflow)}`,
    { method: 'POST' },
  );
}

// ---- Ledger (DM4) ---------------------------------------------------------

/** A good/bad quality label on a ledger row (Phase 5, DM1). */
export type LedgerLabel = 'good' | 'bad';

/** The metadata a ledger LIST row carries — never prompt/output text (§5.3).
 * Phase 5 adds effort/label/category, and an optional match_snippet when the
 * list was searched (DM1/DM3). */
export interface LedgerEntryMeta {
  id: string;
  ts: string;
  workflow: string | null;
  provider: string | null;
  model: string | null;
  project_id: string | null;
  /** Current story title for project_id, resolved server-side (UAT #4). Null when
   *  the story is deleted, legacy, or otherwise unresolvable. */
  project_title: string | null;
  job_id: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens?: number | null;
  cache_write_tokens?: number | null;
  cost_usd: number | null;
  duration_ms: number | null;
  is_error: boolean | null;
  outcome: string | null;
  effort: string | null;
  label: LedgerLabel | null;
  category: string | null;
  /** Present only on rows returned by an output_q/prompt_q search. */
  match_snippet?: string | null;
}

/** The FULL row (fetched on row expand) — includes the prompt/output text and
 * the annotation feedback fields. */
export interface LedgerEntryFull extends LedgerEntryMeta {
  prompt?: string | null;
  system_prompt?: string | null;
  output?: string | null;
  session_id?: string | null;
  outcome_events?: unknown[];
  prompt_feedback?: string | null;
  output_feedback?: string | null;
}

/** A page of ledger metadata. */
export interface LedgerPage {
  entries: LedgerEntryMeta[];
  total: number;
  page: number;
  limit: number;
}

/** The filter set shared by the list + export endpoints. `outcome` accepts the
 * synthetic `unlabeled` value (Binding 4); `output_q`/`prompt_q` search the stored
 * text (DM3) — ledgerQuery appends every truthy key, so no per-field code here. */
export interface LedgerFilters {
  /** GW 3.8 PR2: search by partial story TITLE (was raw project id). The backend
   *  resolves matching stories → their ids → a `project_id ∈ {…}` ledger filter. */
  project_title?: string;
  workflow?: string;
  model?: string;
  outcome?: string;
  ts_from?: string;
  ts_to?: string;
  output_q?: string;
  prompt_q?: string;
}

/** Server-side sort for the ledger list (Task 10b). `by` maps to a stored
 * column; the backend (Task 10a) accepts `sort_by`/`sort_dir`. `ts` is the
 * default (newest-first) order — the "When" header sorts it explicitly (F19).
 * Default order (no sort) stays newest-first. */
export interface LedgerSort {
  by: 'cost' | 'input' | 'output' | 'ts';
  dir: 'asc' | 'desc';
}

function ledgerQuery(filters: LedgerFilters): URLSearchParams {
  const qs = new URLSearchParams();
  (Object.keys(filters) as (keyof LedgerFilters)[]).forEach((key) => {
    const value = filters[key];
    if (value) qs.append(key, value);
  });
  return qs;
}

/** Filtered, paginated ledger metadata (newest first unless `sort` is given). */
export function listLedger(
  filters: LedgerFilters = {},
  page = 1,
  limit = 50,
  sort?: LedgerSort,
): Promise<LedgerPage> {
  const qs = ledgerQuery(filters);
  qs.append('page', String(page));
  qs.append('limit', String(limit));
  if (sort) {
    qs.append('sort_by', sort.by);
    qs.append('sort_dir', sort.dir);
  }
  return request<LedgerPage>(`/studio/ledger?${qs}`);
}

/** The complete row (full prompt/system_prompt/output). 404 unknown. */
export function getLedgerEntry(entryId: string): Promise<LedgerEntryFull> {
  return request<LedgerEntryFull>(`/studio/ledger/${encodeURIComponent(entryId)}`);
}

/** A partial annotation update. Only the fields SENT are written; an explicit
 * null clears one. `label`/`category`/feedback validated server-side (422). */
export interface LedgerLabelBody {
  label?: LedgerLabel | null;
  category?: string | null;
  prompt_feedback?: string | null;
  output_feedback?: string | null;
}

/** Set good/bad label + category + ≤500-char feedback on a row (DM1). Returns
 * the updated full row. 404 unknown id; 422 bad label / unknown category / oversize. */
export function patchLedgerLabel(
  entryId: string,
  body: LedgerLabelBody,
): Promise<LedgerEntryFull> {
  return request<LedgerEntryFull>(
    `/studio/ledger/${encodeURIComponent(entryId)}/label`,
    { method: 'PATCH', body: JSON.stringify(body) },
  );
}

/** The stored Trace-Ledger category set (seeded with the five spec categories). */
export function listLedgerCategories(): Promise<{ categories: string[] }> {
  return request<{ categories: string[] }>('/studio/ledger/categories');
}

/** Add a category (normalized + deduped server-side); returns the full set. */
export function addLedgerCategory(name: string): Promise<{ categories: string[] }> {
  return request<{ categories: string[] }>('/studio/ledger/categories', {
    method: 'POST',
    body: JSON.stringify({ name }),
  });
}

/**
 * Download the current filter's ledger as a jsonl file. The endpoint streams
 * `application/x-ndjson` (NOT JSON) — build a Blob from the raw response, never
 * parse it. The caller triggers the browser download from the returned Blob.
 */
export async function exportLedger(filters: LedgerFilters = {}): Promise<Blob> {
  const qs = ledgerQuery(filters);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), DEFAULT_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/studio/ledger/export?${qs}`, {
      signal: controller.signal,
    });
  } catch (err) {
    if (controller.signal.aborted) throw new ManuscriptApiError(0, TIMEOUT_MESSAGE);
    throw new ManuscriptApiError(0, err instanceof Error ? err.message : 'Network error');
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    throw new ManuscriptApiError(response.status);
  }
  return response.blob();
}

// ---- Rules counters (DM2) -------------------------------------------------

/** One rule's lifetime counters + the derived retire hint (≥3 dismissals). */
export interface RuleCounter {
  fired: number;
  dismissed: number;
  retire_hint: boolean;
}

/** Lifetime fired/dismissed counters for the given rule ids (repeated param). */
export function getRuleCounters(
  ruleIds: string[],
): Promise<{ counters: Record<string, RuleCounter> }> {
  const qs = new URLSearchParams();
  ruleIds.forEach((id) => qs.append('rule_ids', id));
  return request<{ counters: Record<string, RuleCounter> }>(
    `/studio/rules/counters?${qs}`,
  );
}

// ---- Calibration CRUD (REUSED, not rebuilt — plan §5/§6.3) ----------------
// The Rules & Examples panel is the integrated home of the EXISTING
// calibration_service CRUD. These are thin, tokenless wrappers over the
// unchanged `/calibration/*` endpoints (LOCAL_MODE — no JWT). The rows keep
// the Mongo `_id` (the router does not rename it), which is the id the rule
// counters key on.

export type CalibrationDimension =
  | 'structure_tension'
  | 'character_agency'
  | 'voice_originality'
  | 'craft'
  | 'genre_promise'
  | 'resonance';
export type CalibrationRuleType = 'deduction' | 'lookback_trigger' | 'positive_guidance';
export type CalibrationSourceType =
  | 'craft_book'
  | 'web_mined'
  | 'user_scored'
  | 'ai_proposed';

/** An editorial rule as the calibration list returns it (keeps `_id`). */
export interface CalibrationRule {
  _id: string;
  rule: string;
  dimension: CalibrationDimension;
  rule_type: CalibrationRuleType;
  penalty_points?: number | null;
  scope: { level: string; genre?: string | null; project_id?: string | null; chapter_number?: number | null };
  examples: string[];
  active: boolean;
  /** A hard style constraint reaches the Writer's draft-side prompt as a guardrail. */
  hard_constraint?: boolean;
  created_at?: string;
  updated_at?: string;
}

/** The minimal valid create body for a universal-scope editorial rule. */
export interface CalibrationRuleCreate {
  rule: string;
  dimension: CalibrationDimension;
  rule_type: CalibrationRuleType;
  penalty_points?: number | null;
  scope: { level: 'universal' };
  examples?: string[];
  active?: boolean;
  /** Enforced at draft time — reaches the Writer's prompt as a hard guardrail. */
  hard_constraint?: boolean;
}

/** A calibration example as the list returns it (keeps `_id`). */
export interface CalibrationExampleRow {
  _id: string;
  passage: string;
  dimension: CalibrationDimension;
  score: number;
  annotation: string;
  provenance: { source_type: CalibrationSourceType; source_name: string };
  genre?: string | null;
  created_at?: string;
  updated_at?: string;
}

/** The minimal valid create body for a calibration example. */
export interface CalibrationExampleCreate {
  passage: string;
  dimension: CalibrationDimension;
  score: number;
  annotation?: string;
  provenance: { source_type: CalibrationSourceType; source_name: string };
  genre?: string;
}

/** All editorial rules (active only, newest first). Optionally filtered by
 * dimension (Phase 5, DM5 — the backend accepts a `dimension` query param). */
export function listCalibrationRules(
  dimension?: CalibrationDimension,
): Promise<CalibrationRule[]> {
  const qs = dimension ? `?dimension=${encodeURIComponent(dimension)}` : '';
  return request<CalibrationRule[]>(`/calibration/rules${qs}`);
}

/** Create an editorial rule. 422 on an invalid body. */
export function createCalibrationRule(body: CalibrationRuleCreate): Promise<CalibrationRule> {
  return request<CalibrationRule>('/calibration/rules', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

/** Delete an editorial rule (204). 404 unknown · 400 bad id. */
export function deleteCalibrationRule(ruleId: string): Promise<void> {
  return requestVoid(`/calibration/rules/${encodeURIComponent(ruleId)}`, {
    method: 'DELETE',
  });
}

/** All calibration examples (newest first). Optionally filtered by dimension
 * (Phase 5, DM5 — the backend accepts a `dimension` query param). */
export function listCalibrationExamples(
  dimension?: CalibrationDimension,
): Promise<CalibrationExampleRow[]> {
  const qs = dimension ? `?dimension=${encodeURIComponent(dimension)}` : '';
  return request<CalibrationExampleRow[]>(`/calibration/examples${qs}`);
}

/** Create a calibration example. 422 on an invalid body. */
export function createCalibrationExample(
  body: CalibrationExampleCreate,
): Promise<CalibrationExampleRow> {
  return request<CalibrationExampleRow>('/calibration/examples', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

/** Delete a calibration example (204). 404 unknown · 400 bad id. */
export function deleteCalibrationExample(exampleId: string): Promise<void> {
  return requestVoid(`/calibration/examples/${encodeURIComponent(exampleId)}`, {
    method: 'DELETE',
  });
}
