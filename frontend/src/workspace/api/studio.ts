/** Studio: models, ledger, rules and examples. Part of the workspace API client; import from `./api`. */
import { API_BASE, DEFAULT_TIMEOUT_MS, ManuscriptApiError, TIMEOUT_MESSAGE, request, requestVoid } from './client';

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
