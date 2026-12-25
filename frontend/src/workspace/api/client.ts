/** Shared fetch layer: base URL, error type, timeouts. Part of the workspace API client; import from `./api`. */

/** Backend base URL (matches src/api.ts). */
export const API_BASE = 'http://127.0.0.1:8000';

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
export const DEFAULT_TIMEOUT_MS = 15_000;
/**
 * Ceiling for requests that kick off (or synchronously drive) an AI job: a
 * review request, a fix draft, and the discuss round-trip all wait on a model.
 */
export const JOB_TIMEOUT_MS = 60_000;

export const TIMEOUT_MESSAGE = 'The request timed out — is the backend running?';

/** Send a request; any failure becomes a ManuscriptApiError (status 0 = no reply). */
async function send(path: string, options: RequestInit, timeoutMs: number): Promise<Response> {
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
  return response;
}

export async function request<T>(
  path: string,
  options: RequestInit = {},
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<T> {
  const response = await send(path, options, timeoutMs);
  return response.json() as Promise<T>;
}

/** For endpoints that answer 204: an empty body can't be parsed as JSON. */
export async function requestVoid(
  path: string,
  options: RequestInit = {},
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<void> {
  await send(path, options, timeoutMs);
}
