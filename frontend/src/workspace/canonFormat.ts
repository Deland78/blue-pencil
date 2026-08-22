/**
 * Canon display helpers (Phase 3, Task 10).
 *
 * Small, component-free formatting shared by CanonRail + QueueCard + the Canon
 * Book's writer controls (GW 3.4). Kept out of the component files so React Fast
 * Refresh stays happy (a component module must export only components).
 */
import type { CanonImportance } from './api';

/** Human labels for the backend EntityType enum. */
export const ENTITY_LABELS: Record<string, string> = {
  character: 'Character',
  location: 'Location',
  object: 'Object',
  world_rule: 'World rule',
  timeline_event: 'Timeline',
  relationship: 'Relationship',
  plot_thread: 'Plot thread',
  style_guardrail: 'Style guardrail',
  other: 'Other',
};

/** A readable label for an entity: its name, else a humanized type. */
export function entityLabel(name: string | null | undefined, type: string): string {
  if (name && name.trim()) return name;
  return ENTITY_LABELS[type] ?? type;
}

/**
 * The three fact weights as selectable options (shared by the queue's edit form
 * and the Canon Book's add/edit forms — one source of truth, word-labeled so the
 * meaning never rides on hue).
 */
export const IMPORTANCE_OPTIONS: ReadonlyArray<{ value: CanonImportance; label: string }> = [
  { value: 'critical', label: 'Critical' },
  { value: 'normal', label: 'Normal' },
  { value: 'minor', label: 'Minor' },
];

/** The nine EntityType values as selectable options (labels from ENTITY_LABELS). */
export const ENTITY_TYPE_OPTIONS: ReadonlyArray<{ value: string; label: string }> =
  Object.entries(ENTITY_LABELS).map(([value, label]) => ({ value, label }));

/**
 * Normalize the shared add/edit form fields into a request-body fragment (one
 * source of truth for both CanonBookDoc forms): trim the text and name (blank
 * name → omitted), parse from-scene as a base-10 integer — a blank OR a
 * fractional/non-integer entry → omitted, so it can never reach the backend's
 * `Optional[int]` validator as a float and trip a generic (non-honest) 422.
 * Callers layer `entity_type` on top for the create path.
 *
 * KNOWN LIMITATION (deliberate for PR 1b, frontend-only): an omitted
 * `entity_name`/`effective_from` means the backend supersede KEEPS the current
 * value (None = inherit, `canon_service.edit_fact`), so clearing an already-set
 * name or scene to blank is a no-op, not a removal. Un-naming / un-anchoring a
 * fact needs backend null-to-clear support — a tracked follow-up, not a 1b gap.
 */
export function buildFactBody(
  text: string,
  entityName: string,
  importance: CanonImportance,
  fromScene: string,
): { text: string; entity_name?: string; importance: CanonImportance; effective_from?: number } {
  const scene = parseInt(fromScene.trim(), 10);
  return {
    text: text.trim(),
    entity_name: entityName.trim() || undefined,
    importance,
    effective_from: Number.isNaN(scene) ? undefined : scene,
  };
}
