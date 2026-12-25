/** Concept document, beats and outline. Part of the workspace API client; import from `./api`. */
import type { Block } from '../blocks';
import { request } from './client';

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
