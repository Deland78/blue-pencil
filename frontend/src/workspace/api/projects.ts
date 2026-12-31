/** The Library's projects. Part of the workspace API client; import from `./api`. */
import { request } from './client';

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
