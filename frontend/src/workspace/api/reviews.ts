/** Editorial reviews, issues and fixes. Part of the workspace API client; import from `./api`. */
import { JOB_TIMEOUT_MS, request } from './client';
import type { Manuscript } from './documents';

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
