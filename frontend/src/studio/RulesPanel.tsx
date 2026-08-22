/**
 * RulesPanel (Phase 5, Task V8 — voice-studio plan §5.1/§6.3, DM2).
 *
 * The integrated home of the EXISTING calibration CRUD (reused, not rebuilt):
 * the editorial rules and calibration examples that ground the AI editor, listed
 * fresh in the bp- design. The NEW work layered on is the per-rule LIFETIME
 * counters from `GET /studio/rules/counters` — "dismissed M · fired N" (paired,
 * no time-window copy, §5.1) — and the quiet "retire?" hint chip at ≥3 lifetime
 * dismissals (DM2).
 *
 * No dead controls: Add-rule / Add-example POST real bodies; Delete hits the
 * real endpoint. The counters fetch is best-effort — a counters failure never
 * blanks the rules list (the rules loaded fine; the annotation is secondary).
 *
 * Rail hygiene: `unmountedRef` gate after every await (house pattern).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  listCalibrationRules,
  createCalibrationRule,
  deleteCalibrationRule,
  listCalibrationExamples,
  createCalibrationExample,
  deleteCalibrationExample,
  getRuleCounters,
  ManuscriptApiError,
  type CalibrationRule,
  type CalibrationExampleRow,
  type RuleCounter,
  type CalibrationDimension,
  type CalibrationRuleType,
  type CalibrationSourceType,
} from '../workspace/api';

const DIMENSIONS: { value: CalibrationDimension; label: string }[] = [
  { value: 'structure_tension', label: 'Structure & Tension' },
  { value: 'character_agency', label: 'Character Agency' },
  { value: 'voice_originality', label: 'Voice & Originality' },
  { value: 'craft', label: 'Craft' },
  { value: 'genre_promise', label: 'Genre Promise' },
  { value: 'resonance', label: 'Resonance' },
];
const RULE_TYPES: { value: CalibrationRuleType; label: string }[] = [
  { value: 'positive_guidance', label: 'Positive guidance' },
  { value: 'deduction', label: 'Deduction' },
  { value: 'lookback_trigger', label: 'Lookback trigger' },
];
const SOURCE_TYPES: { value: CalibrationSourceType; label: string }[] = [
  { value: 'user_scored', label: 'User scored' },
  { value: 'craft_book', label: 'Craft book' },
  { value: 'web_mined', label: 'Web mined' },
  { value: 'ai_proposed', label: 'AI proposed' },
];

function errText(err: unknown, fallback: string): string {
  if (err instanceof ManuscriptApiError) {
    if (err.status === 0 && /timed out/i.test(err.message)) {
      return 'The studio service is taking too long — try again.';
    }
    return err.detail ?? err.message;
  }
  return fallback;
}

export function RulesPanel() {
  const [rules, setRules] = useState<CalibrationRule[]>([]);
  const [examples, setExamples] = useState<CalibrationExampleRow[]>([]);
  const [counters, setCounters] = useState<Record<string, RuleCounter>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // DM5: filter BOTH the rules and examples lists by dimension. '' = all. A
  // change re-derives `load`, so the effect below re-fetches with the dimension.
  const [dimFilter, setDimFilter] = useState<CalibrationDimension | ''>('');

  const [ruleFormOpen, setRuleFormOpen] = useState(false);
  const [exampleFormOpen, setExampleFormOpen] = useState(false);
  const [busyDelete, setBusyDelete] = useState<Record<string, true>>({});
  const [actionError, setActionError] = useState<string | null>(null);

  const unmountedRef = useRef(false);
  const deleteInFlightRef = useRef<Set<string>>(new Set());
  // Latest-wins guard shared by load() and refresh(): a rapid dimFilter change
  // (or a mutation's refresh landing mid-load) can leave an earlier, slower
  // fetch resolving after a newer one — bump this on every call and only
  // apply a response if it's still the most recent call in flight.
  const loadSeqRef = useRef(0);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
    };
  }, []);

  // Best-effort counters fetch — never gates the panel's load/error.
  const loadCounters = useCallback(async (ruleList: CalibrationRule[]) => {
    const ids = ruleList.map((r) => r._id).filter(Boolean);
    if (ids.length === 0) {
      if (!unmountedRef.current) setCounters({});
      return;
    }
    try {
      const { counters: c } = await getRuleCounters(ids);
      if (unmountedRef.current) return;
      setCounters(c);
    } catch {
      /* leave counters absent — the rows render without the annotation */
    }
  }, []);

  const load = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const dim = dimFilter || undefined;
      const [ruleList, exampleList] = await Promise.all([
        listCalibrationRules(dim),
        listCalibrationExamples(dim),
      ]);
      if (unmountedRef.current || seq !== loadSeqRef.current) return;
      setRules(ruleList);
      setExamples(exampleList);
      void loadCounters(ruleList);
    } catch (err) {
      if (unmountedRef.current || seq !== loadSeqRef.current) return;
      setError(errText(err, 'Could not load your rules and examples.'));
    } finally {
      if (!unmountedRef.current && seq === loadSeqRef.current) setLoading(false);
    }
  }, [loadCounters, dimFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  // Quiet refetch after a mutation (no skeleton flash) — honours the active filter.
  const refresh = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    try {
      const dim = dimFilter || undefined;
      const [ruleList, exampleList] = await Promise.all([
        listCalibrationRules(dim),
        listCalibrationExamples(dim),
      ]);
      if (unmountedRef.current || seq !== loadSeqRef.current) return;
      setRules(ruleList);
      setExamples(exampleList);
      void loadCounters(ruleList);
    } catch {
      /* leave the last-good lists on screen */
    }
  }, [loadCounters, dimFilter]);

  const onDeleteRule = useCallback(
    async (id: string) => {
      if (deleteInFlightRef.current.has(id)) return;
      deleteInFlightRef.current.add(id);
      setBusyDelete((p) => ({ ...p, [id]: true }));
      setActionError(null);
      try {
        await deleteCalibrationRule(id);
        if (unmountedRef.current) return;
        await refresh();
      } catch (err) {
        if (!unmountedRef.current) setActionError(errText(err, "Couldn't delete that rule."));
      } finally {
        deleteInFlightRef.current.delete(id);
        if (!unmountedRef.current) {
          setBusyDelete((p) => {
            const next = { ...p };
            delete next[id];
            return next;
          });
        }
      }
    },
    [refresh],
  );

  const onDeleteExample = useCallback(
    async (id: string) => {
      if (deleteInFlightRef.current.has(id)) return;
      deleteInFlightRef.current.add(id);
      setBusyDelete((p) => ({ ...p, [id]: true }));
      setActionError(null);
      try {
        await deleteCalibrationExample(id);
        if (unmountedRef.current) return;
        await refresh();
      } catch (err) {
        if (!unmountedRef.current) setActionError(errText(err, "Couldn't delete that example."));
      } finally {
        deleteInFlightRef.current.delete(id);
        if (!unmountedRef.current) {
          setBusyDelete((p) => {
            const next = { ...p };
            delete next[id];
            return next;
          });
        }
      }
    },
    [refresh],
  );

  // The section header + dimension filter always render (so a fetch failure
  // never traps the user on a dimension whose fetch fails, with no way to
  // reach "All dimensions") — only the body beneath switches between the
  // loading skeleton, an inline error, and the normal content.
  return (
    <section className="bp-studio-panel" data-testid="bp-studio-rules" aria-label="Rules and examples">
      <header className="bp-studio-head">
        <h2>Rules &amp; Examples</h2>
        <p className="bp-studio-lede">
          The house style the editor reads by. A rule the editor keeps raising and
          you keep waving off earns a quiet "retire?" nudge.
        </p>
      </header>

      {/* DM5: dimension filter over both lists */}
      <div className="bp-rules-filter" role="search">
        <label className="bp-visually-hidden" htmlFor="bp-rules-dim-filter">
          Filter by dimension
        </label>
        <select
          id="bp-rules-dim-filter"
          className="bp-studio-select"
          data-testid="bp-rules-dim-filter"
          value={dimFilter}
          onChange={(e) => setDimFilter(e.target.value as CalibrationDimension | '')}
        >
          <option value="">All dimensions</option>
          {DIMENSIONS.map((d) => (
            <option key={d.value} value={d.value}>
              {d.label}
            </option>
          ))}
        </select>
      </div>

      {loading ? (
        <div className="bp-studio-skel" data-testid="bp-rules-skel" aria-busy="true">
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className="bp-skel-line bp-w-80" />
          ))}
        </div>
      ) : error ? (
        <div className="bp-studio-error" data-testid="bp-rules-error" role="alert">
          <p className="bp-studio-error-lead">Rules and examples couldn't load.</p>
          <p className="bp-detail">{error}</p>
          <button type="button" className="bp-ms-linkbtn" onClick={() => void load()}>
            Try again
          </button>
        </div>
      ) : (
        <>
          {actionError && (
            <p className="bp-studio-row-error" role="alert">
              {actionError}
            </p>
          )}

          {/* ---- Rules ---- */}
          <div className="bp-studio-section">
            <div className="bp-studio-subhead">
              Rules
              <button
                type="button"
                className="bp-btn bp-studio-btn"
                data-testid="bp-rules-add-toggle"
                onClick={() => setRuleFormOpen((v) => !v)}
              >
                {ruleFormOpen ? 'Close' : '+ Add rule'}
              </button>
            </div>

            {ruleFormOpen && (
              <RuleForm
                onCreated={async () => {
                  setRuleFormOpen(false);
                  await refresh();
                }}
              />
            )}

            {rules.length === 0 ? (
              <div className="bp-studio-empty" data-testid="bp-rules-empty">
                <span className="bp-studio-empty-mark" aria-hidden="true">§</span>
                <p>
                  {dimFilter
                    ? 'No rules in this dimension. Clear the filter to see the rest.'
                    : 'No rules yet. Add one and the editor will apply it on the next review.'}
                </p>
              </div>
            ) : (
              <div className="bp-rule-list">
                {rules.map((rule) => (
                  <RuleRow
                    key={rule._id}
                    rule={rule}
                    counter={counters[rule._id] ?? null}
                    deleting={!!busyDelete[rule._id]}
                    onDelete={onDeleteRule}
                  />
                ))}
              </div>
            )}
          </div>

          {/* ---- Examples ---- */}
          <div className="bp-studio-section">
            <div className="bp-studio-subhead">
              Examples
              <button
                type="button"
                className="bp-btn bp-studio-btn"
                data-testid="bp-examples-add-toggle"
                onClick={() => setExampleFormOpen((v) => !v)}
              >
                {exampleFormOpen ? 'Close' : '+ Add example'}
              </button>
            </div>

            {exampleFormOpen && (
              <ExampleForm
                onCreated={async () => {
                  setExampleFormOpen(false);
                  await refresh();
                }}
              />
            )}

            {examples.length === 0 ? (
              <div className="bp-studio-empty" data-testid="bp-examples-empty">
                <span className="bp-studio-empty-mark" aria-hidden="true">“ ”</span>
                <p>
                  {dimFilter
                    ? 'No examples in this dimension. Clear the filter to see the rest.'
                    : 'No scored passages yet. Add a few so the editor calibrates to your taste.'}
                </p>
              </div>
            ) : (
              <div className="bp-example-list">
                {examples.map((ex) => (
                  <div key={ex._id} className="bp-example-row" data-testid={`bp-example-row-${ex._id}`}>
                    <blockquote className="bp-example-passage">{ex.passage}</blockquote>
                    <div className="bp-example-meta">
                      <span className="bp-studio-chip">{ex.dimension}</span>
                      <span className="bp-studio-chip bp-chip-score">{ex.score}/10</span>
                      {ex.annotation && <span className="bp-example-note">{ex.annotation}</span>}
                      <button
                        type="button"
                        className="bp-studio-linkbtn bp-studio-del"
                        onClick={() => void onDeleteExample(ex._id)}
                        disabled={!!busyDelete[ex._id]}
                      >
                        {busyDelete[ex._id] ? 'Deleting…' : 'Delete'}
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// One rule row: rule text + type/dimension chips + the NEW lifetime counters +
// retire hint + delete.
// ---------------------------------------------------------------------------
interface RuleRowProps {
  rule: CalibrationRule;
  counter: RuleCounter | null;
  deleting: boolean;
  onDelete: (id: string) => void;
}

function RuleRow({ rule, counter, deleting, onDelete }: RuleRowProps) {
  return (
    <div className="bp-rule-row" data-testid={`bp-rule-row-${rule._id}`}>
      <p className="bp-rule-text">{rule.rule}</p>
      <div className="bp-rule-meta">
        <span className="bp-studio-chip">{rule.dimension}</span>
        <span className="bp-studio-chip">{rule.rule_type}</span>
        {rule.hard_constraint && (
          // A hard constraint is enforced at draft time. Colourblind-safe: a
          // glyph + the words "hard constraint", never hue alone. (Editing the
          // flag from the list is Phase 5 — this badge only surfaces it.)
          <span
            className="bp-studio-chip bp-rule-hard"
            data-testid="bp-rule-hard"
            title="Hard constraint — enforced at draft time"
          >
            <span aria-hidden="true">⛓ </span>hard constraint
          </span>
        )}
        {counter && (
          <span className="bp-rule-counter" title="Lifetime, across every review">
            dismissed {counter.dismissed} · fired {counter.fired}
          </span>
        )}
        {counter?.retire_hint && (
          <span
            className="bp-retire-hint"
            data-testid="bp-retire-hint"
            title="You've waved this rule off 3+ times — consider retiring it."
          >
            retire?
          </span>
        )}
        <button
          type="button"
          className="bp-studio-linkbtn bp-studio-del"
          onClick={() => onDelete(rule._id)}
          disabled={deleting}
        >
          {deleting ? 'Deleting…' : 'Delete'}
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Add-rule form — POSTs a minimal VALID universal-scope rule (no dead control).
// ---------------------------------------------------------------------------
function RuleForm({ onCreated }: { onCreated: () => void | Promise<void> }) {
  const [text, setText] = useState('');
  const [dimension, setDimension] = useState<CalibrationDimension>('craft');
  const [ruleType, setRuleType] = useState<CalibrationRuleType>('positive_guidance');
  const [penalty, setPenalty] = useState(1);
  const [hardConstraint, setHardConstraint] = useState(false);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const unmountedRef = useRef(false);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
    };
  }, []);

  // A deduction rule's penalty must land in [0.5, 10]. Clearing the number
  // field yields Number('') === 0 (below min), which used to sail past the
  // text-only guard and 422 on the server — validate before submit instead.
  const penaltyInvalid =
    ruleType === 'deduction' && (!Number.isFinite(penalty) || penalty < 0.5 || penalty > 10);

  const submit = async () => {
    const rule = text.trim();
    if (!rule || penaltyInvalid || inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setFormError(null);
    try {
      await createCalibrationRule({
        rule,
        dimension,
        rule_type: ruleType,
        penalty_points: ruleType === 'deduction' ? penalty : null,
        scope: { level: 'universal' },
        hard_constraint: hardConstraint,
      });
      await onCreated();
    } catch (err) {
      if (!unmountedRef.current) setFormError(errText(err, "Couldn't create that rule."));
    } finally {
      inFlight.current = false;
      if (!unmountedRef.current) setSaving(false);
    }
  };

  return (
    <div className="bp-studio-form" data-testid="bp-rule-form">
      <textarea
        className="bp-studio-textarea"
        placeholder="Describe the editorial rule…"
        value={text}
        rows={2}
        onChange={(e) => setText(e.target.value)}
        aria-label="Rule text"
      />
      <div className="bp-studio-form-row">
        <select
          className="bp-studio-select"
          value={dimension}
          onChange={(e) => setDimension(e.target.value as CalibrationDimension)}
          aria-label="Dimension"
        >
          {DIMENSIONS.map((d) => (
            <option key={d.value} value={d.value}>
              {d.label}
            </option>
          ))}
        </select>
        <select
          className="bp-studio-select"
          value={ruleType}
          onChange={(e) => setRuleType(e.target.value as CalibrationRuleType)}
          aria-label="Rule type"
        >
          {RULE_TYPES.map((t) => (
            <option key={t.value} value={t.value}>
              {t.label}
            </option>
          ))}
        </select>
        {ruleType === 'deduction' && (
          <input
            className="bp-studio-input bp-studio-num"
            type="number"
            min={0.5}
            max={10}
            step={0.5}
            value={penalty}
            onChange={(e) => setPenalty(Number(e.target.value))}
            aria-label="Penalty points"
            aria-invalid={penaltyInvalid}
          />
        )}
        <button
          type="button"
          className="bp-btn bp-primary bp-studio-btn"
          onClick={() => void submit()}
          disabled={text.trim().length === 0 || penaltyInvalid || saving}
          aria-busy={saving}
        >
          {saving ? 'Adding…' : 'Add rule'}
        </button>
      </div>
      <label className="bp-studio-check">
        <input
          type="checkbox"
          className="bp-studio-checkbox"
          checked={hardConstraint}
          onChange={(e) => setHardConstraint(e.target.checked)}
        />
        <span className="bp-studio-check-label">Hard constraint — enforced at draft time</span>
      </label>
      {penaltyInvalid && (
        <p className="bp-studio-row-error" role="alert">
          Penalty points must be between 0.5 and 10.
        </p>
      )}
      {formError && (
        <p className="bp-studio-row-error" role="alert">
          {formError}
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Add-example form — POSTs a minimal VALID scored passage.
// ---------------------------------------------------------------------------
function ExampleForm({ onCreated }: { onCreated: () => void | Promise<void> }) {
  const [passage, setPassage] = useState('');
  const [dimension, setDimension] = useState<CalibrationDimension>('craft');
  const [score, setScore] = useState(7);
  const [annotation, setAnnotation] = useState('');
  const [sourceType, setSourceType] = useState<CalibrationSourceType>('user_scored');
  const [sourceName, setSourceName] = useState('you');
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const unmountedRef = useRef(false);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
    };
  }, []);

  // Score must land in [1, 10]. Clearing the number field yields
  // Number('') === 0 (below min), which the passage/source-only guard let
  // through to a server 422 — validate before submit instead.
  const scoreInvalid = !Number.isFinite(score) || score < 1 || score > 10;

  const submit = async () => {
    const text = passage.trim();
    if (!text || !sourceName.trim() || scoreInvalid || inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setFormError(null);
    try {
      await createCalibrationExample({
        passage: text,
        dimension,
        score,
        annotation: annotation.trim(),
        provenance: { source_type: sourceType, source_name: sourceName.trim() },
      });
      await onCreated();
    } catch (err) {
      if (!unmountedRef.current) setFormError(errText(err, "Couldn't create that example."));
    } finally {
      inFlight.current = false;
      if (!unmountedRef.current) setSaving(false);
    }
  };

  return (
    <div className="bp-studio-form" data-testid="bp-example-form">
      <textarea
        className="bp-studio-textarea"
        placeholder="Paste a passage (10–500 words)…"
        value={passage}
        rows={3}
        onChange={(e) => setPassage(e.target.value)}
        aria-label="Example passage"
      />
      <input
        className="bp-studio-input"
        placeholder="One line: why this scores where it does"
        value={annotation}
        onChange={(e) => setAnnotation(e.target.value)}
        aria-label="Annotation"
      />
      <div className="bp-studio-form-row">
        <select
          className="bp-studio-select"
          value={dimension}
          onChange={(e) => setDimension(e.target.value as CalibrationDimension)}
          aria-label="Dimension"
        >
          {DIMENSIONS.map((d) => (
            <option key={d.value} value={d.value}>
              {d.label}
            </option>
          ))}
        </select>
        <input
          className="bp-studio-input bp-studio-num"
          type="number"
          min={1}
          max={10}
          step={0.5}
          value={score}
          onChange={(e) => setScore(Number(e.target.value))}
          aria-label="Score (1–10)"
          aria-invalid={scoreInvalid}
        />
        <select
          className="bp-studio-select"
          value={sourceType}
          onChange={(e) => setSourceType(e.target.value as CalibrationSourceType)}
          aria-label="Source type"
        >
          {SOURCE_TYPES.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        <input
          className="bp-studio-input"
          placeholder="Source"
          value={sourceName}
          onChange={(e) => setSourceName(e.target.value)}
          aria-label="Source name"
        />
        <button
          type="button"
          className="bp-btn bp-primary bp-studio-btn"
          onClick={() => void submit()}
          disabled={passage.trim().length === 0 || scoreInvalid || saving}
          aria-busy={saving}
        >
          {saving ? 'Adding…' : 'Add example'}
        </button>
      </div>
      {scoreInvalid && (
        <p className="bp-studio-row-error" role="alert">
          Score must be between 1 and 10.
        </p>
      )}
      {formError && (
        <p className="bp-studio-row-error" role="alert">
          {formError}
        </p>
      )}
    </div>
  );
}
