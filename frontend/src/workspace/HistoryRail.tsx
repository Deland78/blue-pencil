/**
 * HistoryRail (Phase 1, Task 8; GW3.3 doc-scoped) — one versioned doc's history,
 * manuscript OR concept (the `doc` prop), mounted in the Blue Pencil workspace's
 * History dock. WorkspacePage re-keys this per {project, scope} so a scope flip
 * remounts it against the other doc's version stream.
 *
 * Three jobs, all understated so the manuscript stays the star:
 *  - LIST every saved version (newest first) with its name, date, word count,
 *    and a kind badge (snapshot / restore / imported).
 *  - COMPARE any two selected versions: a block-level diff (same/del/add with
 *    origin styling — AI adds get the blue-pencil wash). If the diff endpoint
 *    fails, fall back to showing both versions in full, side by side (FDD §2.7).
 *  - RESTORE a single selected version. Restore is a never-rewrite operation:
 *    the editor is flushed FIRST (so unsaved typing is versioned, not lost),
 *    the POST returns the UPDATED manuscript, and its blocks are applied to the
 *    editor with autosave suppressed. The version list then grows by one — the
 *    visible proof that history is append-only.
 *
 * States shipped (standing FDD rule): skeleton rows while loading, a plain-words
 * error + retry if the list can't load, and an empty state ("v1 will appear
 * when you first save") before the first snapshot exists.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  listVersions,
  getVersion,
  diffVersions,
  restoreVersion,
  ManuscriptApiError,
  type Block,
  type DocKind,
  type VersionSummary,
  type VersionKind,
  type DocVersion,
  type DiffOp,
} from './api';

export interface HistoryRailProps {
  projectId: string;
  /** Which versioned doc this rail lists/diffs/restores (spec §6). */
  doc: DocKind;
  /**
   * Settle any pending autosave before the restore POST (never-rewrite leg 1).
   * Resolves TRUE only when the editor's current state is on the server;
   * FALSE aborts the restore — overwriting unsaved text would destroy it.
   */
  flushEditor: () => Promise<boolean>;
  /**
   * Apply the restored manuscript's blocks to the editor (never-rewrite leg 2).
   * `updatedAt` (J8-residual) threads the fresh staleness token so the editor's
   * next autosave is CAS-guarded from the start.
   */
  applyRestoredBlocks: (blocks: Block[], updatedAt?: string) => void;
  /**
   * Reference-counted pen freeze for the restore round-trip (WorkspacePage owns
   * the shared editor + count). Acquire once before flush → apply, release once
   * in `finally`; the pen unfreezes only when the LAST concurrent rail operation
   * releases, so an overlapping StoryRail/ReviewRail round-trip can't re-enable
   * the editor mid-flush and lose a keystroke.
   */
  acquireEditorFreeze: () => void;
  releaseEditorFreeze: () => void;
  /**
   * When non-null, Restore renders disabled with this reason as its title — the
   * honest disabled state while the scoped editor isn't ready to receive
   * restored blocks (the lazily-mounted concept editor pre-load).
   */
  restoreDisabledReason?: string | null;
  /**
   * Restore round-trip in flight — WorkspacePage disables the dock's scope tabs
   * on true so a mid-restore scope flip can't re-key (unmount) this rail.
   */
  onBusyChange?: (busy: boolean) => void;
}

// Passive descriptive labels — these render as muted, non-interactive chips
// (U1: the old bare word "restore" collided with the Restore action verb and
// read as a button). "auto-saved" flags the rolling data-safety snapshots.
const KIND_LABEL: Record<VersionKind, string> = {
  manual: 'snapshot',
  restore: 'from a restore',
  import: 'imported',
  auto: 'auto-saved',
};

function fmtDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function fmtWords(n: number): string {
  return `${n.toLocaleString()} ${n === 1 ? 'word' : 'words'}`;
}

/** Fallback plain-text render of a version's blocks (used when diff fails). */
function versionText(v: DocVersion): string {
  return v.blocks.map((b) => b.text).join('\n\n');
}

type FallbackPair = { from: DocVersion; to: DocVersion };

export function HistoryRail({
  projectId,
  doc,
  flushEditor,
  applyRestoredBlocks,
  acquireEditorFreeze,
  releaseEditorFreeze,
  restoreDisabledReason,
  onBusyChange,
}: HistoryRailProps) {
  const [versions, setVersions] = useState<VersionSummary[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  // A refetch that fails AFTER a list was already shown (e.g. the post-restore
  // reload) must not wipe history to a blank error panel. Keep the stale list
  // and surface this inline refresh error + retry instead.
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  // Mirror of `versions` readable synchronously inside loadVersions' catch, so a
  // failed refetch can tell "first load" (wipe → error panel) from "reload of an
  // already-shown list" (keep stale list → inline refresh error).
  const versionsRef = useRef<VersionSummary[] | null>(null);

  // Selection drives both diff (exactly two) and restore (exactly one).
  const [selected, setSelected] = useState<number[]>([]);

  // Diff panel state (exactly two selected).
  const [diff, setDiff] = useState<DiffOp[] | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState<string | null>(null);
  const [fallback, setFallback] = useState<FallbackPair | null>(null);

  const [restoring, setRestoring] = useState(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);

  // Focus target after a successful restore. The Restore button that had focus
  // is unmounted by setSelected([]) — without this, focus would drop to <body>.
  // The History heading (tabIndex={-1}) is a stable, meaningful landing spot.
  const headingRef = useRef<HTMLHeadingElement | null>(null);

  // ---- load / refetch versions --------------------------------------------

  const loadVersions = useCallback(async () => {
    try {
      const list = await listVersions(projectId, doc);
      const next = Array.isArray(list) ? list : [];
      versionsRef.current = next;
      setVersions(next);
      setListError(null);
      setRefreshError(null);
    } catch (err) {
      const msg =
        err instanceof ManuscriptApiError ? err.detail ?? err.message : 'Could not load history';
      const had = versionsRef.current;
      if (had && had.length > 0) {
        // A list was already on screen — keep it, flag the refresh inline.
        setRefreshError(msg);
      } else {
        setListError(msg);
        versionsRef.current = [];
        setVersions([]);
      }
    }
  }, [projectId, doc]);

  useEffect(() => {
    versionsRef.current = versions;
  }, [versions]);

  useEffect(() => {
    let active = true;
    versionsRef.current = null;
    setVersions(null);
    void (async () => {
      if (!active) return;
      await loadVersions();
    })();
    return () => {
      active = false;
    };
  }, [loadVersions, reloadKey]);

  // ---- diff when exactly two are selected ---------------------------------

  useEffect(() => {
    if (selected.length !== 2) {
      setDiff(null);
      setDiffError(null);
      setFallback(null);
      setDiffLoading(false);
      return;
    }
    const [from, to] = [...selected].sort((a, b) => a - b);
    let active = true;
    setDiff(null);
    setDiffError(null);
    setFallback(null);
    setDiffLoading(true);
    void (async () => {
      try {
        const ops = await diffVersions(projectId, from, to, doc);
        if (!active) return;
        setDiff(ops);
      } catch {
        // Diff failed — fall back to showing both versions in full (FDD §2.7).
        try {
          const [fv, tv] = await Promise.all([
            getVersion(projectId, from, doc),
            getVersion(projectId, to, doc),
          ]);
          if (!active) return;
          setFallback({ from: fv, to: tv });
        } catch (err2) {
          if (!active) return;
          setDiffError(
            err2 instanceof ManuscriptApiError
              ? err2.detail ?? err2.message
              : "Couldn't compare these versions.",
          );
        }
      } finally {
        if (active) setDiffLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [selected, projectId, doc]);

  // ---- interactions --------------------------------------------------------

  const toggle = useCallback((number: number) => {
    setSelected((cur) =>
      cur.includes(number) ? cur.filter((n) => n !== number) : [...cur, number].slice(-2),
    );
  }, []);

  const onRestore = useCallback(async () => {
    if (selected.length !== 1 || restoring || restoreDisabledReason != null) return;
    const number = selected[0];
    setRestoring(true);
    setRestoreError(null);
    // Signal the round-trip so WorkspacePage can lock the scope tabs (a mid-flight
    // scope flip would re-key/unmount this rail). Balanced by the `finally` below.
    onBusyChange?.(true);
    // Freeze the pen for the whole round-trip: a keystroke landing between
    // flush-resolve and applyBlocks would be overwritten versionless. Acquire is
    // unconditional past the guard above; the matching release lives in
    // `finally`, so the two balance on every path (including the failed-flush
    // early return, which runs `finally`).
    acquireEditorFreeze();
    try {
      // Leg 1: flush any pending autosave BEFORE the POST, so unsaved typing is
      // captured by the backend's auto-snapshot instead of being overwritten.
      // A FAILED flush means the typed text exists ONLY in the editor —
      // proceeding would destroy it permanently. Abort before the POST.
      const flushed = await flushEditor();
      if (!flushed) {
        setRestoreError(
          "Restore canceled — your latest changes couldn't be saved first. Nothing was restored.",
        );
        return;
      }
      // The POST returns the UPDATED doc (append-only: a new version).
      const ms = await restoreVersion(projectId, number, doc);
      // Leg 2: hand the restored blocks to the editor (autosave suppressed),
      // with the fresh staleness token so the next autosave is CAS-guarded.
      applyRestoredBlocks(ms.blocks, ms.updated_at);
      setSelected([]);
      // The list grows by one — visible proof that history is never rewritten.
      await loadVersions();
      // The focused Restore button just unmounted (setSelected([])); land focus
      // on the surviving History heading rather than letting it fall to <body>.
      headingRef.current?.focus();
    } catch (err) {
      setRestoreError(
        err instanceof ManuscriptApiError
          ? err.detail ?? err.message
          : "Couldn't restore that version — nothing was changed.",
      );
    } finally {
      // Release the freeze on every path (abort/error/success). The pen only
      // actually unfreezes once every concurrent rail operation has released.
      releaseEditorFreeze();
      setRestoring(false);
      onBusyChange?.(false);
    }
  }, [selected, restoring, restoreDisabledReason, projectId, doc, flushEditor, applyRestoredBlocks, acquireEditorFreeze, releaseEditorFreeze, loadVersions, onBusyChange]);

  const retryList = useCallback(() => {
    setListError(null);
    setVersions(null);
    setReloadKey((k) => k + 1);
  }, []);

  // Retry a failed post-load refetch WITHOUT dropping the stale list to a
  // skeleton — just try to fetch again in place.
  const retryRefresh = useCallback(() => {
    void loadVersions();
  }, [loadVersions]);

  // ---- render --------------------------------------------------------------

  const selectionCount = selected.length;
  // Restore only renders on the sole-selected row, so only this single string is
  // ever reachable (the zero-/two-selection branches were dead).
  const restoreTitle = 'Restore this version as a new version';
  // Doc-scoped noun for the list-error lead (spec §6 copy).
  const docNoun = doc === 'concept' ? 'concept' : 'manuscript';

  return (
    <section className="bp-history" aria-label="Version history" data-testid="bp-history-slot">
      <div className="bp-hist-head">
        <h3 ref={headingRef} tabIndex={-1}>History</h3>
        {versions && versions.length > 0 && (
          <span className="bp-hist-count">{versions.length}</span>
        )}
      </div>

      {/* list body: error / loading / empty / rows.
          Order matters for TypeScript narrowing: checking listError first, then
          versions === null, leaves `versions` provably non-null in the last two
          branches (a first-load failure always sets versions to [] alongside
          listError, so error-before-skeleton is behavior-identical). */}
      {listError ? (
        <div className="bp-hist-error" role="alert">
          <p className="bp-hist-error-lead">This {docNoun}'s history wouldn't load.</p>
          <p className="bp-detail">{listError}</p>
          <button type="button" className="bp-ms-linkbtn" onClick={retryList}>
            Try again
          </button>
        </div>
      ) : versions === null ? (
        <div className="bp-hist-body" data-testid="bp-history-loading" aria-hidden="true">
          {[0, 1, 2].map((i) => (
            <div className="bp-hist-skel" key={i}>
              <span className="bp-skel-line bp-w-60" />
              <span className="bp-skel-line bp-w-40" />
            </div>
          ))}
        </div>
      ) : versions.length === 0 ? (
        <div className="bp-hist-empty">
          <span className="bp-hist-empty-mark" aria-hidden="true">§</span>
          <p>v1 will appear when you first save.</p>
        </div>
      ) : (
        <>
          {refreshError && (
            <div className="bp-hist-refresh-error" role="alert">
              <span className="bp-detail">Couldn't refresh history: {refreshError}</span>
              <button type="button" className="bp-ms-linkbtn" onClick={retryRefresh}>
                Retry
              </button>
            </div>
          )}
          <div className="bp-hist-body">
            {[...versions].sort((a, b) => b.number - a.number).map((v) => {
              const isSel = selected.includes(v.number);
              // Restore lives ON the sole-selected row (U1): the writer clicks a
              // version and the action is right there, not marooned + disabled at
              // the panel bottom. The row is a PLAIN container holding two SIBLING
              // native buttons — a select button (aria-pressed, spans the row
              // body) and, when this is the sole selection, a Restore button. No
              // nesting: a control inside a role=button is invisible to screen
              // readers (ARIA children-presentational).
              const showRestore = isSel && selectionCount === 1;
              return (
                <div
                  key={v.id}
                  className={`bp-version-row${isSel ? ' bp-selected' : ''}${restoring ? ' bp-row-busy' : ''}`}
                >
                  <button
                    type="button"
                    className="bp-version-select"
                    data-testid="bp-version-row"
                    aria-pressed={isSel}
                    disabled={restoring}
                    onClick={() => toggle(v.number)}
                  >
                    <span className="bp-version-tick" aria-hidden="true">
                      v{v.number}
                    </span>
                    <span className="bp-version-main">
                      <span className="bp-version-name">{v.name || `Version ${v.number}`}</span>
                      <span className="bp-version-meta">
                        {fmtDate(v.created_at) && <span>{fmtDate(v.created_at)}</span>}
                        {typeof v.word_count === 'number' && <span>{fmtWords(v.word_count)}</span>}
                      </span>
                    </span>
                    <span className={`bp-version-kind bp-kind-${v.kind}`}>{KIND_LABEL[v.kind]}</span>
                  </button>
                  {showRestore && (
                    <button
                      type="button"
                      className="bp-version-restore"
                      onClick={() => { void onRestore(); }}
                      disabled={restoring || restoreDisabledReason != null}
                      aria-busy={restoring}
                      title={restoreDisabledReason ?? restoreTitle}
                    >
                      {restoring ? 'Restoring…' : 'Restore'}
                    </button>
                  )}
                </div>
              );
            })}
          </div>

          <div className="bp-hist-actions">
            <span className="bp-hist-hint">
              {selectionCount === 0
                ? 'Select a version to restore, or two to compare.'
                : selectionCount === 1
                  ? 'Click Restore on the selected version, or pick a second to compare.'
                  : 'Comparing two versions.'}
            </span>
          </div>

          {restoreError && (
            <div className="bp-hist-restore-error" role="alert">
              {restoreError}
            </div>
          )}

          {selectionCount === 2 && (
            <div className="bp-diff" aria-label="Version comparison">
              {(() => {
                const [from, to] = [...selected].sort((a, b) => a - b);
                return (
                  <div className="bp-diff-head">
                    Comparing <b>v{from}</b> → <b>v{to}</b>
                  </div>
                );
              })()}

              {diffLoading ? (
                <div className="bp-diff-loading" data-testid="bp-diff-loading" aria-busy="true">
                  <span className="bp-skel-line bp-w-80" />
                  <span className="bp-skel-line bp-w-60" />
                </div>
              ) : diff ? (
                <div className="bp-diff-body" data-testid="bp-diff-ops">
                  {diff.map((op, i) =>
                    op.op === 'del' ? (
                      <del key={i} className="bp-diff-del">
                        {op.text}
                      </del>
                    ) : op.op === 'add' ? (
                      <ins key={i} className="bp-diff-add" data-origin={op.origin}>
                        {op.text}
                      </ins>
                    ) : (
                      <span key={i} className="bp-diff-same">
                        {op.text}
                      </span>
                    ),
                  )}
                </div>
              ) : fallback ? (
                <div className="bp-diff-fallbackwrap" data-testid="bp-diff-fallback">
                  <p className="bp-detail">
                    Couldn't compute a diff — showing both versions in full.
                  </p>
                  <div className="bp-diff-cols">
                    <div className="bp-diff-col">
                      <div className="bp-diff-col-head">v{fallback.from.number}</div>
                      <div className="bp-diff-col-text">{versionText(fallback.from)}</div>
                    </div>
                    <div className="bp-diff-col">
                      <div className="bp-diff-col-head">v{fallback.to.number}</div>
                      <div className="bp-diff-col-text">{versionText(fallback.to)}</div>
                    </div>
                  </div>
                </div>
              ) : diffError ? (
                <div className="bp-diff-error" role="alert">
                  {diffError}
                </div>
              ) : null}
            </div>
          )}
        </>
      )}
    </section>
  );
}
