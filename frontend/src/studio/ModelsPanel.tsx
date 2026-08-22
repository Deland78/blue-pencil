/**
 * ModelsPanel (Phase 5, Task V8 — voice-studio plan §5.2, DM3).
 *
 * Model routing as data: one editable row per *routable* workflow (the effective
 * model + effort, an "override" badge, save, reset-to-default) and the read-only
 * *managed* rows (§4.1 — continuity verify/repair, canon extraction) rendered as
 * honest policy descriptions, visibly NOT controls (no dropdown, no button — a
 * managed route is a two-tier escalation, not a single-model pick).
 *
 * No dead controls: the model dropdown offers ONLY the storable aliases
 * (opus/sonnet/haiku/fable) — never an option the server would 422. Effort is
 * model-gated (Binding 7): haiku carries NO effort, so its effort select is
 * disabled and the PUT omits effort (null). Save round-trips `PUT /studio/models`
 * and locks the row while in flight (synchronous in-flight ref → a double-click
 * never double-fires). A 422 (a stale view racing another writer) surfaces as a
 * translated row error, not a crash.
 *
 * Rail hygiene: `unmountedRef` gate after every await (house pattern).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  getStudioModels,
  putStudioModels,
  resetStudioModel,
  ManuscriptApiError,
  type StudioModels,
  type ModelRoute,
  type ModelAlias,
  type RouteEffort,
  type WorkflowMeta,
  type WorkflowRole,
} from '../workspace/api';

const ALIASES: readonly ModelAlias[] = ['opus', 'sonnet', 'haiku', 'fable'];
const EFFORTS: readonly RouteEffort[] = ['low', 'medium', 'high', 'xhigh'];

/** Effort is valid only on opus/sonnet/fable — NOT haiku (Binding 7). */
function supportsEffort(model: ModelAlias): boolean {
  return model !== 'haiku';
}

/**
 * The step name shown in the panel, suffixed with its editorial role (b2).
 *
 * Dot-segment compare, NEVER a substring: `table.rewriter` + `writer` →
 * `table.rewriter.writer` (the `writer` inside `rewriter` is not the trailing
 * segment), but `table.riff.writer` + `writer` stays put. With no role we show
 * the bare id (no dead suffix). Exported for the panel's unit tests. Co-located
 * with the panel (a pure helper, not a component) so it's tested alongside it.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function workflowDisplayName(workflow: string, role?: WorkflowRole | null): string {
  if (!role) return workflow;
  if (workflow === role || workflow.endsWith('.' + role)) return workflow;
  return `${workflow}.${role}`;
}

// ---------------------------------------------------------------------------
// A keyboard-reachable ⓘ tooltip carrying the advisory row metadata (Task b).
// The tooltip span stays in the DOM (visually hidden until :hover/:focus-visible
// via CSS) so screen readers can reach it through aria-describedby. Advisory
// only — there is deliberately NO "reset to recommended" action here.
//
// `showRecommendation` gates the "Best fit" rec line (F7): a MANAGED row is not
// routable, so recommending a route the writer CANNOT set is misleading (and for
// continuity.verify it contradicts the row's own escalation description). Managed
// usage passes `false` → description only; routable rows keep the rec line.
// ---------------------------------------------------------------------------
function InfoTip({
  workflow,
  meta,
  showRecommendation = true,
}: {
  workflow: string;
  meta: WorkflowMeta;
  showRecommendation?: boolean;
}) {
  const tipId = `bp-mtip-${workflow}`;
  const rec = `${meta.recommended_model}/${meta.recommended_effort ?? '—'}`;
  return (
    <span className="bp-model-info-wrap">
      <button
        type="button"
        className="bp-model-info"
        data-testid={`bp-model-info-${workflow}`}
        aria-describedby={tipId}
        aria-label={`About ${workflow}`}
      >
        <span aria-hidden="true">ⓘ</span>
      </button>
      <span role="tooltip" id={tipId} className="bp-model-tip">
        <span className="bp-model-tip-desc">{meta.description}</span>
        {showRecommendation && (
          <span className="bp-model-tip-rec">Best fit for cost·quality: {rec}</span>
        )}
      </span>
    </span>
  );
}

function errText(err: unknown, fallback: string): string {
  if (err instanceof ManuscriptApiError) {
    if (err.status === 0 && /timed out/i.test(err.message)) {
      return 'The studio service is taking too long — try again.';
    }
    return err.detail ?? err.message;
  }
  return fallback;
}

export function ModelsPanel() {
  const [data, setData] = useState<StudioModels | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<Record<string, 'save' | 'reset'>>({});
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});

  const unmountedRef = useRef(false);
  const inFlightRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
    };
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const d = await getStudioModels();
      if (unmountedRef.current) return;
      setData(d);
    } catch (err) {
      if (unmountedRef.current) return;
      setError(errText(err, 'Could not load model routing.'));
    } finally {
      if (!unmountedRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const clearRowError = (workflow: string) =>
    setRowErrors((prev) => {
      if (!(workflow in prev)) return prev;
      const next = { ...prev };
      delete next[workflow];
      return next;
    });

  const onSave = useCallback(
    async (workflow: string, model: ModelAlias, effort: RouteEffort | null) => {
      if (inFlightRef.current.has(workflow)) return;
      inFlightRef.current.add(workflow);
      setBusy((p) => ({ ...p, [workflow]: 'save' }));
      clearRowError(workflow);
      try {
        const fresh = await putStudioModels({ [workflow]: { model, effort } });
        if (unmountedRef.current) return;
        setData(fresh);
      } catch (err) {
        if (unmountedRef.current) return;
        setRowErrors((p) => ({ ...p, [workflow]: errText(err, "Couldn't save that route.") }));
      } finally {
        inFlightRef.current.delete(workflow);
        if (!unmountedRef.current) {
          setBusy((p) => {
            const next = { ...p };
            delete next[workflow];
            return next;
          });
        }
      }
    },
    [],
  );

  const onReset = useCallback(async (workflow: string) => {
    if (inFlightRef.current.has(workflow)) return;
    inFlightRef.current.add(workflow);
    setBusy((p) => ({ ...p, [workflow]: 'reset' }));
    clearRowError(workflow);
    try {
      const result = await resetStudioModel(workflow);
      if (unmountedRef.current) return;
      setData((prev) =>
        prev
          ? {
              ...prev,
              routes: {
                ...prev.routes,
                [workflow]: { model: result.model, effort: result.effort, is_override: false },
              },
            }
          : prev,
      );
    } catch (err) {
      if (unmountedRef.current) return;
      setRowErrors((p) => ({ ...p, [workflow]: errText(err, "Couldn't reset that route.") }));
    } finally {
      inFlightRef.current.delete(workflow);
      if (!unmountedRef.current) {
        setBusy((p) => {
          const next = { ...p };
          delete next[workflow];
          return next;
        });
      }
    }
  }, []);

  if (loading) {
    return (
      <section className="bp-studio-panel" data-testid="bp-studio-models" aria-label="Models">
        <div className="bp-studio-skel" data-testid="bp-models-skel" aria-busy="true">
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className="bp-skel-line bp-w-80" />
          ))}
        </div>
      </section>
    );
  }

  if (error) {
    return (
      <section className="bp-studio-panel" data-testid="bp-studio-models" aria-label="Models">
        <div className="bp-studio-error" data-testid="bp-models-error" role="alert">
          <p className="bp-studio-error-lead">Model routing couldn't load.</p>
          <p className="bp-detail">{error}</p>
          <button type="button" className="bp-ms-linkbtn" onClick={() => void load()}>
            Try again
          </button>
        </div>
      </section>
    );
  }

  const routeEntries = data ? Object.entries(data.routes) : [];
  const managed = data?.managed ?? [];
  const isEmpty = routeEntries.length === 0 && managed.length === 0;

  return (
    <section className="bp-studio-panel" data-testid="bp-studio-models" aria-label="Models">
      <header className="bp-studio-head">
        <h2>Models</h2>
        <p className="bp-studio-lede">
          Which model runs each step. A change takes effect on the next run of that
          step — and shows up on that step's ledger row.
        </p>
      </header>

      {isEmpty ? (
        <div className="bp-studio-empty" data-testid="bp-models-empty">
          <span className="bp-studio-empty-mark" aria-hidden="true">⌗</span>
          <p>No routable workflows are registered yet.</p>
        </div>
      ) : (
        <>
          <div className="bp-model-rows">
            {routeEntries.map(([workflow, route]) => (
              // Keyed by the persisted route so a save/reset remounts the row
              // with a fresh draft — no set-state-in-effect to re-sync (a
              // keystroke never changes this key, so mid-edit drafts survive).
              <ModelRow
                key={`${workflow}:${route.model}:${route.effort}`}
                workflow={workflow}
                route={route}
                busy={busy[workflow] ?? null}
                error={rowErrors[workflow] ?? null}
                onSave={onSave}
                onReset={onReset}
              />
            ))}
          </div>

          {managed.length > 0 && (
            <div className="bp-managed">
              <div className="bp-studio-subhead">
                Managed
                <span className="bp-studio-sub-note">
                  Owned by the continuity gate / extraction pipeline — an escalation,
                  not a single model. Shown for transparency; not editable here.
                </span>
              </div>
              {managed.map((row) => (
                <div
                  key={row.workflow}
                  className="bp-managed-row"
                  data-testid={`bp-managed-row-${row.workflow}`}
                >
                  <span className="bp-model-wf">
                    <span className="bp-model-wf-name">
                      {workflowDisplayName(row.workflow, row.meta?.role)}
                    </span>
                    {row.meta && (
                      <InfoTip workflow={row.workflow} meta={row.meta} showRecommendation={false} />
                    )}
                  </span>
                  <span className="bp-managed-desc">{row.description}</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// One editable route row: model + effort selects, override badge, save, reset.
// ---------------------------------------------------------------------------
interface ModelRowProps {
  workflow: string;
  route: ModelRoute;
  busy: 'save' | 'reset' | null;
  error: string | null;
  onSave: (workflow: string, model: ModelAlias, effort: RouteEffort | null) => void;
  onReset: (workflow: string) => void;
}

function ModelRow({ workflow, route, busy, error, onSave, onReset }: ModelRowProps) {
  // Initial draft = the persisted route. The parent remounts this row (via a
  // route-derived key) after a save/reset, so the draft re-seeds naturally —
  // no set-state-in-effect needed to keep it in sync.
  const [model, setModel] = useState<ModelAlias>(route.model);
  const [effort, setEffort] = useState<RouteEffort | null>(route.effort);

  const effortAllowed = supportsEffort(model);
  // Switching model gates effort: haiku drops it to null; leaving haiku for an
  // effort-capable alias seeds a sensible default so the PUT is valid.
  const onModelChange = (m: ModelAlias) => {
    setModel(m);
    if (!supportsEffort(m)) setEffort(null);
    else if (effort == null) setEffort('high');
  };

  const dirty = model !== route.model || effort !== route.effort;
  const saving = busy === 'save';
  const resetting = busy === 'reset';

  return (
    <div className="bp-model-row" data-testid={`bp-model-row-${workflow}`}>
      <span className="bp-model-wf">
        <span className="bp-model-wf-name">{workflowDisplayName(workflow, route.meta?.role)}</span>
        {route.meta && <InfoTip workflow={workflow} meta={route.meta} />}
        {route.is_override && (
          <span className="bp-model-override-badge" data-testid="bp-model-override">
            override
          </span>
        )}
      </span>

      <span className="bp-model-controls">
        <label className="bp-visually-hidden" htmlFor={`model-${workflow}`}>
          Model for {workflow}
        </label>
        <select
          id={`model-${workflow}`}
          className="bp-studio-select"
          data-testid={`bp-model-select-${workflow}`}
          value={model}
          disabled={saving || resetting}
          onChange={(e) => onModelChange(e.target.value as ModelAlias)}
        >
          {ALIASES.map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </select>

        <label className="bp-visually-hidden" htmlFor={`effort-${workflow}`}>
          Effort for {workflow}
        </label>
        <select
          id={`effort-${workflow}`}
          className="bp-studio-select"
          data-testid={`bp-model-effort-${workflow}`}
          value={effort ?? ''}
          disabled={!effortAllowed || saving || resetting}
          onChange={(e) => setEffort((e.target.value || null) as RouteEffort | null)}
          title={effortAllowed ? undefined : 'haiku routes carry no effort'}
        >
          {/* haiku carries no effort — an honest "—" placeholder, not a dead pick */}
          {!effortAllowed && <option value="">—</option>}
          {EFFORTS.map((eff) => (
            <option key={eff} value={eff}>
              {eff}
            </option>
          ))}
        </select>

        <button
          type="button"
          className="bp-btn bp-primary bp-studio-btn"
          data-testid={`bp-model-save-${workflow}`}
          onClick={() => onSave(workflow, model, effort)}
          disabled={!dirty || saving || resetting}
          aria-busy={saving}
        >
          {saving ? 'Saving…' : 'Save'}
        </button>

        {route.is_override && (
          <button
            type="button"
            className="bp-btn bp-studio-btn"
            data-testid={`bp-model-reset-${workflow}`}
            onClick={() => onReset(workflow)}
            disabled={saving || resetting}
            aria-busy={resetting}
          >
            {resetting ? 'Resetting…' : 'Reset'}
          </button>
        )}
      </span>

      {error && (
        <p className="bp-studio-row-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
