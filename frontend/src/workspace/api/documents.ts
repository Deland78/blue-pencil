/** Manuscript and versioned documents, plus story file export/import. Part of the workspace API client; import from `./api`. */
import type { Block, Origin } from '../blocks';
import { API_BASE, ManuscriptApiError, request } from './client';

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
