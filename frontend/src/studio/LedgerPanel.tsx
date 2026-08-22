/**
 * LedgerPanel — the Trace Ledger (Phase 5, DM1/DM3/DM4).
 *
 * Every AI call, as data: a filter bar (project / workflow / model / outcome /
 * effort-bearing rows / date range) + an output/prompt text search over paginated
 * METADATA rows (the list is light — no full prompt/output text; a searched row
 * carries a small match_snippet). Expanding a row fetches `GET /studio/ledger/{id}`
 * for the full prompt/output AND an annotation editor: a good/bad label, a
 * category from the stored set (add-new inline), and ≤500-char prompt/output
 * feedback, saved via `PATCH /studio/ledger/{id}/label`.
 *
 * Colorblind-safe (the writer has red-green colorblindness): the good/bad label
 * always carries a glyph + text, never colour alone; the "bad" badge also uses a
 * dashed border as a redundant non-hue cue.
 *
 * Rail hygiene: `unmountedRef` gate after every await (house pattern).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  listLedger,
  getLedgerEntry,
  exportLedger,
  patchLedgerLabel,
  listLedgerCategories,
  addLedgerCategory,
  fmtUsd,
  ManuscriptApiError,
  type LedgerFilters,
  type LedgerSort,
  type LedgerPage,
  type LedgerEntryMeta,
  type LedgerEntryFull,
  type LedgerLabel,
  type LedgerLabelBody,
} from '../workspace/api';

// The CURRENT routable/managed workflows (source of truth co-located here — the
// retired review.discuss + jazz.* are gone; the desk + categorize workflows are
// in). Keep in step with backend DEFAULT_MODEL_ROUTES + MANAGED_WORKFLOWS.
const WORKFLOW_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: 'All workflows' },
  { value: 'review.letter', label: 'review.letter' },
  { value: 'review.comments', label: 'review.comments' },
  { value: 'review.fix', label: 'review.fix' },
  { value: 'table.editor', label: 'table.editor' },
  { value: 'table.writer', label: 'table.writer' },
  { value: 'table.proposal', label: 'table.proposal' },
  { value: 'table.riff.editor', label: 'table.riff.editor' },
  { value: 'table.riff.writer', label: 'table.riff.writer' },
  { value: 'table.riff.pitches', label: 'table.riff.pitches' },
  { value: 'table.categorize', label: 'table.categorize' },
  { value: 'story.expand', label: 'story.expand' },
  { value: 'voice.digest', label: 'voice.digest' },
  { value: 'voice.propose', label: 'voice.propose' },
  { value: 'canon.ask', label: 'canon.ask' },
  { value: 'canon.extraction', label: 'canon.extraction' },
  { value: 'continuity.verify', label: 'continuity.verify' },
  { value: 'continuity.repair', label: 'continuity.repair' },
];

const OUTCOME_OPTIONS: { value: string; label: string }[] = [
  { value: '', label: 'Any outcome' },
  { value: 'accepted', label: 'accepted' },
  { value: 'dismissed', label: 'dismissed' },
  { value: 'partially_applied', label: 'partially applied' },
  // "no outcome recorded yet" — pre-3.0 rows + not-yet-decided rows (Binding 4).
  { value: 'unlabeled', label: 'unlabeled' },
];

const PAGE_LIMIT = 50;

function errText(err: unknown, fallback: string): string {
  if (err instanceof ManuscriptApiError) {
    if (err.status === 0 && /timed out/i.test(err.message)) {
      return 'The ledger service is taking too long — try again.';
    }
    return err.detail ?? err.message;
  }
  return fallback;
}

const fmtCost = fmtUsd;
function fmtNum(v: number | null): string {
  return typeof v === 'number' ? v.toLocaleString() : '—';
}
function fmtTs(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString();
}

/** Highlight every case-insensitive hit of `term` in `text` (no HTML injection —
 * builds React nodes). */
function highlight(text: string, term: string): React.ReactNode {
  if (!term) return text;
  const lower = text.toLowerCase();
  const t = term.toLowerCase();
  const nodes: React.ReactNode[] = [];
  let i = 0;
  let key = 0;
  for (;;) {
    const idx = lower.indexOf(t, i);
    if (idx < 0) {
      nodes.push(text.slice(i));
      break;
    }
    if (idx > i) nodes.push(text.slice(i, idx));
    nodes.push(<mark key={key++}>{text.slice(idx, idx + term.length)}</mark>);
    i = idx + term.length;
  }
  return nodes;
}

// testid slug per sortable column (the `by` value is the backend column name).
const SORT_SLUG: Record<LedgerSort['by'], string> = {
  input: 'in',
  output: 'out',
  cost: 'cost',
  ts: 'when',
};

/** A clickable ledger column header that drives server-side sort. The active
 * column shows its direction as a glyph appended to the label (▲ asc / ▼ desc) —
 * colourblind-safe: nothing rides on colour.
 *
 * The default (no explicit sort) order IS ts-desc, so with `sort === null` the
 * "When" (`by="ts"`) header is the effective active column: it renders ▼ /
 * aria-sort="descending" so the writer can see the current primary sort. A
 * non-ts sort takes over as the sole active column (When goes inert). */
function SortHeader({
  label,
  by,
  sort,
  onSort,
}: {
  label: string;
  by: LedgerSort['by'];
  sort: LedgerSort | null;
  onSort: (by: LedgerSort['by']) => void;
}) {
  // No explicit sort ⇒ the implicit ts-desc default; only the ts header adopts
  // it so exactly one column is ever active.
  const effective: LedgerSort | null = sort ?? (by === 'ts' ? { by: 'ts', dir: 'desc' } : null);
  const active = effective !== null && effective.by === by;
  const glyph = active ? (effective.dir === 'asc' ? '▲' : '▼') : '';
  const ariaSort: React.AriaAttributes['aria-sort'] = active
    ? effective.dir === 'asc'
      ? 'ascending'
      : 'descending'
    : 'none';
  return (
    <button
      type="button"
      role="columnheader"
      className={`bp-ledger-sortbtn${active ? ' bp-sorted' : ''}`}
      data-testid={`bp-ledger-sort-${SORT_SLUG[by]}`}
      aria-sort={ariaSort}
      onClick={() => onSort(by)}
    >
      {label}
      {active && (
        <span className="bp-ledger-sort-glyph" aria-hidden="true">
          {glyph}
        </span>
      )}
    </button>
  );
}

export function LedgerPanel() {
  const [draft, setDraft] = useState<LedgerFilters>({});
  const [applied, setApplied] = useState<LedgerFilters>({});
  const [searchScope, setSearchScope] = useState<'output' | 'prompt'>('output');
  const [searchText, setSearchText] = useState('');
  const [sort, setSort] = useState<LedgerSort | null>(null);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<LedgerPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, LedgerEntryFull>>({});
  const [detailLoading, setDetailLoading] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<Record<string, string>>({});

  const [categories, setCategories] = useState<string[]>([]);
  const [labelDrafts, setLabelDrafts] = useState<Record<string, LedgerLabelBody>>({});
  const [savingLabel, setSavingLabel] = useState<string | null>(null);
  const [labelError, setLabelError] = useState<Record<string, string>>({});
  const [newCategory, setNewCategory] = useState('');

  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const [categoriesError, setCategoriesError] = useState<string | null>(null);

  const unmountedRef = useRef(false);
  const exportInFlightRef = useRef(false);
  const loadSeqRef = useRef(0);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
    };
  }, []);

  // The category set is fetched once — the annotation editor + add-category
  // control read it. A failure is surfaced (not swallowed): a row whose stored
  // category didn't load would otherwise silently read as "— none —".
  const loadCategories = useCallback(async () => {
    setCategoriesError(null);
    try {
      const { categories: cats } = await listLedgerCategories();
      if (unmountedRef.current) return;
      setCategories(cats);
    } catch (err) {
      if (unmountedRef.current) return;
      setCategoriesError(errText(err, "Couldn't load the category list."));
    }
  }, []);

  useEffect(() => {
    void loadCategories();
  }, [loadCategories]);

  const load = useCallback(
    async (filters: LedgerFilters, pageNum: number, sortBy: LedgerSort | null) => {
      const seq = ++loadSeqRef.current;
      setLoading(true);
      setError(null);
      try {
        const d = await listLedger(filters, pageNum, PAGE_LIMIT, sortBy ?? undefined);
        if (unmountedRef.current || seq !== loadSeqRef.current) return;
        setData(d);
      } catch (err) {
        if (unmountedRef.current || seq !== loadSeqRef.current) return;
        setError(errText(err, 'Could not load the ledger.'));
      } finally {
        if (!unmountedRef.current && seq === loadSeqRef.current) setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    void load(applied, page, sort);
  }, [load, applied, page, sort]);

  // Header click: first click on a column sorts it descending; clicking the
  // active column toggles asc/desc. Any sort change resets to page 1 so the
  // writer sees the top of the new order.
  const onSortClick = (by: LedgerSort['by']) => {
    setSort((s) => (s?.by === by ? { by, dir: s.dir === 'desc' ? 'asc' : 'desc' } : { by, dir: 'desc' }));
    setPage(1);
  };

  const onApply = () => {
    setExpandedId(null);
    const next: LedgerFilters = { ...draft };
    delete next.output_q;
    delete next.prompt_q;
    const term = searchText.trim();
    if (term) next[searchScope === 'output' ? 'output_q' : 'prompt_q'] = term;
    setApplied(next);
    setPage(1);
  };

  const setField = (key: keyof LedgerFilters, value: string) =>
    setDraft((prev) => {
      const next = { ...prev };
      if (value) next[key] = value;
      else delete next[key];
      return next;
    });

  const onToggleRow = useCallback(
    async (id: string) => {
      if (expandedId === id) {
        setExpandedId(null);
        return;
      }
      setExpandedId(id);
      setNewCategory('');
      if (details[id] || detailLoading === id) return;
      setDetailLoading(id);
      setDetailError((p) => {
        const next = { ...p };
        delete next[id];
        return next;
      });
      try {
        const full = await getLedgerEntry(id);
        if (unmountedRef.current) return;
        setDetails((p) => ({ ...p, [id]: full }));
        // Seed the annotation editor from the persisted row.
        setLabelDrafts((p) => ({
          ...p,
          [id]: {
            label: full.label ?? null,
            category: full.category ?? null,
            prompt_feedback: full.prompt_feedback ?? '',
            output_feedback: full.output_feedback ?? '',
          },
        }));
      } catch (err) {
        if (unmountedRef.current) return;
        setDetailError((p) => ({ ...p, [id]: errText(err, "Couldn't load this entry.") }));
      } finally {
        if (!unmountedRef.current) setDetailLoading((cur) => (cur === id ? null : cur));
      }
    },
    [expandedId, details, detailLoading],
  );

  const setLabelField = (id: string, patch: Partial<LedgerLabelBody>) =>
    setLabelDrafts((p) => ({ ...p, [id]: { ...p[id], ...patch } }));

  const onAddCategory = useCallback(
    async (id: string) => {
      const name = newCategory.trim();
      if (!name) return;
      try {
        const prev = categories;
        const { categories: cats } = await addLedgerCategory(name);
        if (unmountedRef.current) return;
        setCategories(cats);
        // Select whatever the server actually added — never re-derive the
        // normalized slug client-side (that duplicates backend `_normalize`
        // and drifts). If the category already existed, the diff is empty
        // and the row's selection is left unchanged.
        const added = cats.filter((c) => !prev.includes(c));
        if (added.length === 1) {
          setLabelDrafts((p) => ({ ...p, [id]: { ...p[id], category: added[0] } }));
        }
        setNewCategory('');
      } catch (err) {
        if (!unmountedRef.current) {
          setLabelError((p) => ({ ...p, [id]: errText(err, "Couldn't add that category.") }));
        }
      }
    },
    [newCategory, categories],
  );

  const onSaveLabel = useCallback(
    async (id: string) => {
      const body = labelDrafts[id];
      if (!body) return;
      setSavingLabel(id);
      setLabelError((p) => {
        const next = { ...p };
        delete next[id];
        return next;
      });
      try {
        const updated = await patchLedgerLabel(id, body);
        if (unmountedRef.current) return;
        setDetails((p) => ({ ...p, [id]: updated }));
        // reflect the new label/category in the list row without a full reload
        setData((prev) =>
          prev
            ? {
                ...prev,
                entries: prev.entries.map((e) =>
                  e.id === id
                    ? { ...e, label: updated.label, category: updated.category }
                    : e,
                ),
              }
            : prev,
        );
      } catch (err) {
        if (!unmountedRef.current) {
          setLabelError((p) => ({ ...p, [id]: errText(err, "Couldn't save the label.") }));
        }
      } finally {
        if (!unmountedRef.current) setSavingLabel((cur) => (cur === id ? null : cur));
      }
    },
    [labelDrafts],
  );

  const onExport = useCallback(async () => {
    if (exportInFlightRef.current) return;
    exportInFlightRef.current = true;
    setExporting(true);
    setExportError(null);
    try {
      const blob = await exportLedger(applied);
      if (unmountedRef.current) return;
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'ledger.jsonl';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (err) {
      if (!unmountedRef.current) setExportError(errText(err, "Couldn't export the ledger."));
    } finally {
      exportInFlightRef.current = false;
      if (!unmountedRef.current) setExporting(false);
    }
  }, [applied]);

  const entries = data?.entries ?? [];
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_LIMIT));
  const searchTerm = applied.output_q ?? applied.prompt_q ?? '';

  return (
    <section className="bp-studio-panel" data-testid="bp-studio-ledger" aria-label="Trace Ledger">
      <header className="bp-studio-head">
        <h2>Trace Ledger</h2>
        <p className="bp-studio-lede">
          Every AI call — the model, the effort, the tokens, the cost, the
          outcome. Open a row for the exact prompt and response, and to label it
          good or bad with a category and feedback.
        </p>
      </header>

      {/* filter bar */}
      <div className="bp-ledger-filters" role="search">
        <input
          className="bp-studio-input"
          data-testid="bp-ledger-filter-project"
          placeholder="Story title"
          value={draft.project_title ?? ''}
          onChange={(e) => setField('project_title', e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') onApply();
          }}
          aria-label="Filter by story title"
        />
        <select
          className="bp-studio-select"
          data-testid="bp-ledger-filter-workflow"
          value={draft.workflow ?? ''}
          onChange={(e) => setField('workflow', e.target.value)}
          aria-label="Filter by workflow"
        >
          {WORKFLOW_OPTIONS.map((o) => (
            <option key={o.value || 'all'} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <input
          className="bp-studio-input"
          data-testid="bp-ledger-filter-model"
          placeholder="Model id"
          value={draft.model ?? ''}
          onChange={(e) => setField('model', e.target.value)}
          aria-label="Filter by model id"
        />
        <select
          className="bp-studio-select"
          data-testid="bp-ledger-filter-outcome"
          value={draft.outcome ?? ''}
          onChange={(e) => setField('outcome', e.target.value)}
          aria-label="Filter by outcome"
        >
          {OUTCOME_OPTIONS.map((o) => (
            <option key={o.value || 'any'} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        {/* text search over the stored output/prompt (DM3) */}
        <select
          className="bp-studio-select"
          data-testid="bp-ledger-search-scope"
          value={searchScope}
          onChange={(e) => setSearchScope(e.target.value as 'output' | 'prompt')}
          aria-label="Search field"
        >
          <option value="output">Search output</option>
          <option value="prompt">Search prompt</option>
        </select>
        <input
          className="bp-studio-input"
          data-testid="bp-ledger-search"
          placeholder="Search text…"
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') onApply();
          }}
          aria-label="Search output or prompt text"
        />
        <input
          className="bp-studio-input"
          type="datetime-local"
          data-testid="bp-ledger-filter-from"
          value={draft.ts_from ?? ''}
          onChange={(e) => setField('ts_from', e.target.value)}
          aria-label="From date"
        />
        <input
          className="bp-studio-input"
          type="datetime-local"
          data-testid="bp-ledger-filter-to"
          value={draft.ts_to ?? ''}
          onChange={(e) => setField('ts_to', e.target.value)}
          aria-label="To date"
        />
        <button
          type="button"
          className="bp-btn bp-primary bp-studio-btn"
          data-testid="bp-ledger-apply"
          onClick={onApply}
          disabled={loading}
        >
          Apply
        </button>
        <button
          type="button"
          className="bp-btn bp-studio-btn"
          data-testid="bp-ledger-export"
          onClick={() => void onExport()}
          disabled={exporting}
          aria-busy={exporting}
        >
          {exporting ? 'Exporting…' : 'Export jsonl'}
        </button>
      </div>
      {exportError && (
        <p className="bp-studio-row-error" role="alert">
          {exportError}
        </p>
      )}
      {categoriesError && (
        <p
          className="bp-studio-row-error"
          role="alert"
          data-testid="bp-ledger-categories-error"
        >
          {categoriesError}{' '}
          <button
            type="button"
            className="bp-ms-linkbtn"
            onClick={() => void loadCategories()}
          >
            Try again
          </button>
        </p>
      )}

      {loading ? (
        <div className="bp-studio-skel" data-testid="bp-ledger-skel" aria-busy="true">
          {[0, 1, 2, 3, 4].map((i) => (
            <span key={i} className="bp-skel-line bp-w-80" />
          ))}
        </div>
      ) : error ? (
        <div className="bp-studio-error" data-testid="bp-ledger-error" role="alert">
          <p className="bp-studio-error-lead">The ledger couldn't load.</p>
          <p className="bp-detail">{error}</p>
          <button type="button" className="bp-ms-linkbtn" onClick={() => void load(applied, page, sort)}>
            Try again
          </button>
        </div>
      ) : entries.length === 0 ? (
        page > 1 ? (
          <div className="bp-studio-empty" data-testid="bp-ledger-empty-page">
            <span className="bp-studio-empty-mark" aria-hidden="true">▤</span>
            <p>No more calls on this page. Earlier pages still have entries.</p>
            <button
              type="button"
              className="bp-btn bp-studio-btn"
              data-testid="bp-ledger-empty-back"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              ← Newer
            </button>
          </div>
        ) : (
          <div className="bp-studio-empty" data-testid="bp-ledger-empty">
            <span className="bp-studio-empty-mark" aria-hidden="true">▤</span>
            <p>No calls match these filters yet.</p>
          </div>
        )
      ) : (
        <>
          <div className="bp-ledger-table" role="table">
            <div className="bp-ledger-hrow" role="row">
              <SortHeader label="When" by="ts" sort={sort} onSort={onSortClick} />
              <span>Story</span>
              <span>Workflow</span>
              <span>Model</span>
              <span>Effort</span>
              <SortHeader label="In" by="input" sort={sort} onSort={onSortClick} />
              <SortHeader label="Out" by="output" sort={sort} onSort={onSortClick} />
              <span>Cache (r/w)</span>
              <SortHeader label="Cost" by="cost" sort={sort} onSort={onSortClick} />
              <span>Outcome</span>
            </div>
            {entries.map((row: LedgerEntryMeta) => {
              const open = expandedId === row.id;
              const full = details[row.id];
              const ld = labelDrafts[row.id];
              // Always include the row's own current category even if the
              // category set failed to load — otherwise a saved category
              // silently reads as "— none —" and the writer can't select it.
              const catOptions = ld
                ? Array.from(new Set([...(ld.category ? [ld.category] : []), ...categories]))
                : categories;
              return (
                <div key={row.id} className="bp-ledger-entry">
                  <button
                    type="button"
                    className={`bp-ledger-row${open ? ' bp-open' : ''}${row.is_error ? ' bp-row-err' : ''}`}
                    data-testid={`bp-ledger-row-${row.id}`}
                    onClick={() => void onToggleRow(row.id)}
                    aria-expanded={open}
                  >
                    <span className="bp-ledger-ts">{fmtTs(row.ts)}</span>
                    <span className="bp-ledger-story" title={row.project_title ?? undefined}>
                      {row.project_title ?? '—'}
                    </span>
                    <span className="bp-ledger-wf">{row.workflow ?? '—'}</span>
                    <span className="bp-ledger-model">{row.model ?? '—'}</span>
                    <span className="bp-ledger-effort">{row.effort ?? '—'}</span>
                    <span className="bp-ledger-tok" data-testid="bp-ledger-in">
                      {fmtNum(row.input_tokens)}
                    </span>
                    <span className="bp-ledger-tok" data-testid="bp-ledger-out">
                      {fmtNum(row.output_tokens)}
                    </span>
                    <span className="bp-ledger-cache">
                      {fmtNum(row.cache_read_tokens ?? null)} / {fmtNum(row.cache_write_tokens ?? null)}
                    </span>
                    <span className="bp-ledger-cost">{fmtCost(row.cost_usd)}</span>
                    <span className="bp-ledger-outcome">
                      {row.outcome ?? (row.is_error ? 'error' : '—')}
                      {row.label && (
                        <span className={`bp-ledger-label-badge bp-label-${row.label}`}>
                          {row.label === 'good' ? '✓ good' : '✗ bad'}
                        </span>
                      )}
                    </span>
                  </button>

                  {row.match_snippet && (
                    <p
                      className="bp-ledger-snippet"
                      data-testid={`bp-ledger-snippet-${row.id}`}
                    >
                      {highlight(row.match_snippet, searchTerm)}
                    </p>
                  )}

                  {open && (
                    <div className="bp-ledger-detail" data-testid={`bp-ledger-detail-${row.id}`}>
                      {detailLoading === row.id ? (
                        <div className="bp-studio-skel" aria-busy="true">
                          <span className="bp-skel-line bp-w-80" />
                          <span className="bp-skel-line bp-w-60" />
                        </div>
                      ) : detailError[row.id] ? (
                        <p className="bp-studio-row-error" role="alert">
                          {detailError[row.id]}
                        </p>
                      ) : full && ld ? (
                        <>
                          {full.system_prompt && (
                            <div className="bp-ledger-block">
                              <div className="bp-ledger-block-h">System prompt</div>
                              <pre className="bp-ledger-pre">{full.system_prompt}</pre>
                            </div>
                          )}
                          <div className="bp-ledger-block">
                            <div className="bp-ledger-block-h">Prompt</div>
                            <pre className="bp-ledger-pre">{full.prompt ?? '(none)'}</pre>
                          </div>
                          <div className="bp-ledger-block">
                            <div className="bp-ledger-block-h">Output</div>
                            <pre className="bp-ledger-pre">{full.output ?? '(none)'}</pre>
                          </div>

                          {/* annotation editor (DM1) */}
                          <div
                            className="bp-ledger-annotate"
                            data-testid={`bp-ledger-annotate-${row.id}`}
                          >
                            <div className="bp-ledger-annotate-row">
                              <span className="bp-ledger-annotate-h">Label</span>
                              {(['good', 'bad'] as LedgerLabel[]).map((lab) => (
                                <button
                                  key={lab}
                                  type="button"
                                  data-label={lab}
                                  data-testid={`bp-ledger-label-${lab}-${row.id}`}
                                  className={`bp-ledger-labelbtn${ld.label === lab ? ' bp-active' : ''}`}
                                  aria-pressed={ld.label === lab}
                                  onClick={() =>
                                    setLabelField(row.id, {
                                      label: ld.label === lab ? null : lab,
                                    })
                                  }
                                >
                                  {lab === 'good' ? '✓ Good' : '✗ Bad'}
                                </button>
                              ))}
                            </div>

                            <div className="bp-ledger-annotate-row">
                              <span className="bp-ledger-annotate-h">Category</span>
                              <select
                                className="bp-studio-select"
                                data-testid={`bp-ledger-category-${row.id}`}
                                value={ld.category ?? ''}
                                onChange={(e) =>
                                  setLabelField(row.id, { category: e.target.value || null })
                                }
                                aria-label="Category"
                              >
                                <option value="">— none —</option>
                                {catOptions.map((c) => (
                                  <option key={c} value={c}>
                                    {c}
                                  </option>
                                ))}
                              </select>
                              <input
                                className="bp-studio-input"
                                data-testid={`bp-ledger-newcat-${row.id}`}
                                placeholder="add category…"
                                value={newCategory}
                                onChange={(e) => setNewCategory(e.target.value)}
                                aria-label="Add a new category"
                              />
                              <button
                                type="button"
                                className="bp-btn bp-studio-btn"
                                data-testid={`bp-ledger-addcat-${row.id}`}
                                onClick={() => void onAddCategory(row.id)}
                                disabled={!newCategory.trim()}
                              >
                                Add
                              </button>
                            </div>

                            <div className="bp-ledger-annotate-row">
                              <span className="bp-ledger-annotate-h">Prompt note</span>
                              <textarea
                                className="bp-ledger-feedback"
                                data-testid={`bp-ledger-promptfb-${row.id}`}
                                maxLength={500}
                                value={ld.prompt_feedback ?? ''}
                                onChange={(e) =>
                                  setLabelField(row.id, { prompt_feedback: e.target.value })
                                }
                                aria-label="Prompt feedback (max 500 chars)"
                              />
                            </div>
                            <div className="bp-ledger-annotate-row">
                              <span className="bp-ledger-annotate-h">Output note</span>
                              <textarea
                                className="bp-ledger-feedback"
                                data-testid={`bp-ledger-outputfb-${row.id}`}
                                maxLength={500}
                                value={ld.output_feedback ?? ''}
                                onChange={(e) =>
                                  setLabelField(row.id, { output_feedback: e.target.value })
                                }
                                aria-label="Output feedback (max 500 chars)"
                              />
                            </div>

                            <div className="bp-ledger-annotate-row">
                              <button
                                type="button"
                                className="bp-btn bp-primary bp-studio-btn bp-ledger-annotate-save"
                                data-testid={`bp-ledger-save-${row.id}`}
                                onClick={() => void onSaveLabel(row.id)}
                                disabled={savingLabel === row.id}
                                aria-busy={savingLabel === row.id}
                              >
                                {savingLabel === row.id ? 'Saving…' : 'Save label'}
                              </button>
                              {labelError[row.id] && (
                                <span className="bp-studio-row-error" role="alert">
                                  {labelError[row.id]}
                                </span>
                              )}
                            </div>
                          </div>
                        </>
                      ) : null}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          <div className="bp-ledger-pager">
            <button
              type="button"
              className="bp-btn bp-studio-btn"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || loading}
            >
              ← Newer
            </button>
            <span className="bp-ledger-pageinfo">
              Page {page} of {pageCount} · {total.toLocaleString()} calls
            </span>
            <button
              type="button"
              className="bp-btn bp-studio-btn"
              onClick={() => setPage((p) => Math.min(pageCount, p + 1))}
              disabled={page >= pageCount || loading}
            >
              Older →
            </button>
          </div>
        </>
      )}
    </section>
  );
}
