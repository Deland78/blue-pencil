/**
 * Pure formatting/derivation helpers for project cards and the workspace
 * header (Phase 1, Task 6). Kept out of the component files so React Fast
 * Refresh stays happy, and so the routing/word-count logic is unit-testable
 * without rendering.
 */
import type { ProjectMeta } from './api';

/**
 * The destination route for a project card. The legacy chapter view at
 * `/projects/:id` was deleted (GW3 P6 B2) and the long-form story types retired
 * (B4), so every project opens the one surviving view — the manuscript workspace.
 * Kept as a helper so the card and any future caller share one source of truth
 * (and never emit the removed route, which would be a dead control).
 */
export function projectHref(project: ProjectMeta): string {
  return `/write/${project.id}`;
}

const FORM_LABELS: Record<string, string> = {
  flash_fiction: 'Flash fiction',
  short_story: 'Short story',
};

/** Human label for a project's form; absent/unknown story_type falls back to short story. */
export function formLabel(storyType?: string): string {
  return FORM_LABELS[storyType ?? 'short_story'] ?? 'Short story';
}

/**
 * The top-bar live-meter label: a locale-grouped count + the word(s) noun.
 * Shared so the meter's copy lives in one place (`5` → "5 words", `1` → "1
 * word").
 */
export function fmtWords(n: number): string {
  return `${n.toLocaleString()} ${n === 1 ? 'word' : 'words'}`;
}

/** Short "Jul 24, 2026" date from an ISO stamp; empty string on absence/garbage. */
export function fmtEditedDate(iso?: string): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/**
 * The project-card meta line (GW3.6 slice 4): the live manuscript word count and
 * when it was last edited — replacing the old target-length range. The count +
 * edit stamp are supplied by the list endpoint (`word_count` / `last_edited_at`).
 * A brand-new project with nothing written yet reads "Not started"; otherwise
 * "12,430 words · edited Jul 24, 2026" (the date is dropped if unknown).
 */
export function cardMetaLabel(project: ProjectMeta): string {
  const words = project.word_count ?? 0;
  const edited = fmtEditedDate(project.last_edited_at);
  if (words <= 0) return edited ? `Not started · ${edited}` : 'Not started';
  const wordPart = fmtWords(words);
  return edited ? `${wordPart} · edited ${edited}` : wordPart;
}

/**
 * Library ordering (GW3.6 slice 4): most-recently-edited first. Sorts by
 * `last_edited_at`, falling back to `updated_at` then `created_at`. ISO strings
 * compare chronologically as text, and Array.sort is stable so equal stamps keep
 * their prior order. Returns a NEW array — never mutates the input.
 */
export function sortProjectsByRecency(projects: ProjectMeta[]): ProjectMeta[] {
  const key = (p: ProjectMeta): string => p.last_edited_at ?? p.updated_at ?? p.created_at ?? '';
  return [...projects].sort((a, b) => key(b).localeCompare(key(a)));
}
