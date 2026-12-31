/** Background jobs and their event streams. Part of the workspace API client; import from `./api`. */
import { API_BASE, request } from './client';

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
  /** The target's return value, once terminal (shape depends on `type`). */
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
 * by type/status and cap the count — a caller that
 * only needs the newest done row fetches one instead of the whole history. Callers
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
