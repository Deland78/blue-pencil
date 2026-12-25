/**
 * JobTray (Phase 1, Task 6) — this project's active/recent background jobs,
 * bottom-right of the workspace.
 *
 * Data flow, deliberately WITHOUT polling (roadmap done-criterion 5 greps
 * `workspace/` for setInterval): an initial GET of the job list on mount, then
 * one `EventSource` per RENDERED still-running job (never the whole 50-job
 * list — browsers cap concurrent HTTP/1.1 connections per host, and orphaned
 * "running" jobs left behind by dev-server reloads would otherwise pin
 * never-closing streams until every fetch to the backend hangs). Jobs stuck
 * non-terminal for over 30 minutes are treated as stale and get no stream.
 *
 * On stream error we do a ONE-SHOT job snapshot to reconcile status/error —
 * a single GET, not a reconnect loop — and never re-stream that job. Quiet
 * when there are no jobs; plain-words error + retry when the list can't load.
 */
import { useEffect, useRef, useState } from 'react';
import {
  cancelJob,
  listJobs,
  getJob,
  jobEventsUrl,
  ManuscriptApiError,
  ORPHANED_ERROR_PREFIX,
  TERMINAL_JOB_STATES,
  type Job,
  type JobStatus,
} from './api';

/** Newest-first cap on rendered jobs; streams are opened for these ONLY. */
const MAX_SHOWN = 5;

/** A job non-terminal for longer than this is presumed orphaned (backend died
 * mid-job, e.g. a --reload restart); render it as stale, never stream it. */
const STALE_MS = 30 * 60 * 1000;

function isTerminal(status: JobStatus): boolean {
  return (TERMINAL_JOB_STATES as readonly string[]).includes(status);
}

/** A job that finished WITHOUT needing the writer's attention — its result was
 * delivered into the workspace (the letter/diff/canon), so a lingering card is
 * noise. These auto-clear from the tray; `failed` jobs stay (they carry a
 * reason and a reason to retry). */
function isResolvedSuccess(status: JobStatus): boolean {
  return status === 'done' || status === 'canceled';
}

/** A `failed` job the boot reaper marked as an orphan (a row a server restart
 * left non-terminal — no worker survives a restart). There is nothing to retry
 * and no writer action to take, so the ghost auto-clears rather than showing a
 * scary reason line. A GENUINE failure (any other error) still renders. */
function isOrphanedGhost(job: Job): boolean {
  return job.status === 'failed' && !!job.error?.startsWith(ORPHANED_ERROR_PREFIX);
}

/** The single tray-hide predicate: a job that should never render OR stream —
 * either its result already landed in the workspace (resolved-success) or it's
 * an orphaned ghost a restart left behind. Used by both the streamable and the
 * visible filters so the two can never drift apart. */
function isHiddenFromTray(job: Job): boolean {
  return isResolvedSuccess(job.status) || isOrphanedGhost(job);
}

/** Non-terminal and started/created more than STALE_MS ago. */
function isStale(job: Job): boolean {
  if (isTerminal(job.status)) return false;
  const stamp = job.started_at ?? job.created_at;
  if (!stamp) return false;
  const t = Date.parse(stamp);
  return Number.isFinite(t) && Date.now() - t > STALE_MS;
}

/** A short, human label for a job type like "concept.final_revision". A
 * malformed/legacy job can arrive without a `type`; fall back rather than let a
 * missing field throw and take the whole tray (and app) down. */
function jobLabel(job: Job): string {
  return (job.type || 'background job').replace(/[._]/g, ' ');
}

const STATE_WORDS: Record<JobStatus, string> = {
  queued: 'queued',
  running: 'working',
  done: 'done',
  failed: 'failed',
  canceled: 'canceled',
};

export function JobTray({ projectId }: { projectId: string }) {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [progress, setProgress] = useState<Record<string, string>>({});
  // Jobs whose stream dropped AND whose reconcile snapshot also failed.
  const [connLost, setConnLost] = useState<Record<string, boolean>>({});
  // Jobs whose stream errored once (mirrors deadRef into state so render can
  // reflect "no longer watching live" without reading a ref during render).
  const [streamDropped, setStreamDropped] = useState<Record<string, boolean>>({});
  // Bumping this re-runs the initial job fetch; retry drives it from a click.
  const [reloadKey, setReloadKey] = useState(0);
  // Cards the writer has manually dismissed (a failed/stuck job they've seen).
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(new Set());
  // Jobs whose cancel request failed, so the card can say so.
  const [cancelFailed, setCancelFailed] = useState<Record<string, boolean>>({});
  // The drawer is collapsed to an unobtrusive pill by default; the writer slides
  // it open. Keeps background work from floating over the manuscript/letter.
  const [open, setOpen] = useState(false);
  const sourcesRef = useRef<Map<string, EventSource>>(new Map());
  // Jobs whose stream errored once: never open another stream for them
  // (one-shot reconcile only — reopening on error would amount to polling).
  const deadRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const list = await listJobs(projectId);
        if (!active) return;
        setJobs(list);
        setError(null);
      } catch (err) {
        if (!active) return;
        setError(err instanceof ManuscriptApiError ? err.detail ?? err.message : 'Could not load jobs');
        setJobs([]);
      }
    })();
    return () => { active = false; };
  }, [projectId, reloadKey]);

  const retry = () => {
    setError(null);
    setJobs(null);
    setReloadKey((k) => k + 1);
  };

  const dismiss = (id: string) =>
    setDismissedIds((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });

  const patchJob = (id: string, patch: Partial<Job>) =>
    setJobs((prev) => (prev ? prev.map((j) => (j.id === id ? { ...j, ...patch } : j)) : prev));

  const cancel = async (id: string) => {
    setCancelFailed((prev) => ({ ...prev, [id]: false }));
    patchJob(id, { cancel_requested: true });
    try {
      const row = await cancelJob(id);
      // Only a terminal answer is news here. A `running` one may already be
      // out of date: the stream can deliver "canceled" before this resolves.
      if (isTerminal(row.status)) patchJob(id, { status: row.status, error: row.error });
    } catch {
      patchJob(id, { cancel_requested: false });
      setCancelFailed((prev) => ({ ...prev, [id]: true }));
    }
  };

  // Open one SSE tail per RENDERED still-running job — exactly the slice the
  // tray shows, never the full list (see header comment). EventSource is
  // absent in jsdom; guarding keeps unit tests (and any SSR) from throwing.
  useEffect(() => {
    if (!jobs || typeof EventSource === 'undefined') return;
    const sources = sourcesRef.current;
    const dead = deadRef.current;

    /** One-shot snapshot reconcile after a stream drop or terminal event. */
    const reconcile = async (jobId: string) => {
      try {
        const snap = await getJob(jobId);
        setJobs((prev) =>
          prev
            ? prev.map((j) =>
                j.id === jobId
                  ? { ...j, status: snap.status, error: snap.error ?? j.error, finished_at: snap.finished_at ?? j.finished_at }
                  : j,
              )
            : prev,
        );
      } catch {
        setConnLost((prev) => ({ ...prev, [jobId]: true }));
      }
    };

    // Resolved-success jobs never render, so they must not consume the
    // MAX_SHOWN streaming budget — otherwise a running job sitting below five
    // freshly-done ones would go unwatched. Stream the shown slice.
    const streamable = jobs
      .filter((j) => !isHiddenFromTray(j))
      .slice(0, MAX_SHOWN);
    for (const job of streamable) {
      if (isTerminal(job.status) || isStale(job) || dead.has(job.id) || sources.has(job.id)) continue;

      const es = new EventSource(jobEventsUrl(job.id));
      const jobId = job.id;

      const applyStatus = (status: JobStatus) => {
        setJobs((prev) => (prev ? prev.map((j) => (j.id === jobId ? { ...j, status } : j)) : prev));
        if (isTerminal(status)) {
          es.close();
          sources.delete(jobId);
          // The status event carries no failure message; one snapshot fills
          // in `error` (and finished_at) so failed jobs say why.
          void reconcile(jobId);
        }
      };

      es.addEventListener('status', (ev: MessageEvent) => {
        try {
          const data = JSON.parse(ev.data) as { status?: JobStatus };
          if (data.status) applyStatus(data.status);
        } catch { /* ignore malformed frame */ }
      });
      // Multi-step jobs announce each step, with what they have spent so far
      // (backend: services/job_progress.py).
      es.addEventListener('progress', (ev: MessageEvent) => {
        try {
          const data = JSON.parse(ev.data) as { label?: string; message?: string; note?: string };
          const text = data.label ?? data.message ?? data.note;
          if (text) setProgress((prev) => ({ ...prev, [jobId]: text }));
        } catch { /* ignore malformed frame */ }
      });
      // The browser surfaces the server's normal end-of-stream close as an
      // error too. Close our side, never re-stream this job, and reconcile
      // once against the DB so the tray shows the real final status instead
      // of an eternal spinner.
      es.onerror = () => {
        es.close();
        sources.delete(jobId);
        dead.add(jobId);
        setStreamDropped((prev) => (prev[jobId] ? prev : { ...prev, [jobId]: true }));
        void reconcile(jobId);
      };

      sources.set(jobId, es);
    }
  }, [jobs]);

  // Tear down every stream on unmount.
  useEffect(() => {
    const sources = sourcesRef.current;
    return () => {
      sources.forEach((es) => es.close());
      sources.clear();
    };
  }, []);

  // Quiet when idle. The tray surfaces only jobs that still want the writer's
  // awareness: in progress, failed, or stale. A succeeded job's result already
  // landed in the workspace, so it auto-clears rather than piling up; manually
  // dismissed cards drop too. (First fetch: jobs === null and no error.)
  if (!jobs && !error) return null;
  const visible = (jobs ?? []).filter(
    (j) => !dismissedIds.has(j.id) && !isHiddenFromTray(j),
  );
  const shown = visible.slice(0, MAX_SHOWN);
  // Nothing worth surfacing and no load error → render nothing at all.
  if (!error && shown.length === 0) return null;

  // The collapsed pill summarises at a glance: a live spinner if anything is
  // working, else a status dot (red if something failed / the list errored,
  // amber if a job went stale).
  const anyRunning = shown.some((j) => j.status === 'running' || j.status === 'queued');
  const anyBad = !!error || shown.some((j) => j.status === 'failed');
  const anyStale = shown.some((j) => isStale(j));
  const dotClass = anyBad ? 'bp-failed' : anyStale ? 'bp-stale' : 'bp-done';
  const count = shown.length;
  // Colourblind-safe: the collapsed pill's status must NOT ride on the dot's hue
  // alone — carry a redundant word (and thread it into the aria-label, since the
  // dot is aria-hidden). "done" needs no word (the neutral count already reads).
  const attentionWord = error || anyBad ? 'attention' : anyStale ? 'stale' : null;
  const summary = error
    ? "jobs — couldn't load"
    : `${count} ${count === 1 ? 'job' : 'jobs'}`;

  return (
    <div className="bp-tray" data-testid="bp-job-tray">
      <div
        className={`bp-tray-panel${open ? '' : ' bp-collapsed'}`}
        data-testid="bp-tray-panel"
        aria-hidden={!open}
      >
      {error && (
        <div className="bp-job bp-job-error" role="alert">
          <div className="bp-jrow">
            <span className="bp-jdot bp-failed" />
            <span className="bp-jl">Couldn't load jobs</span>
          </div>
          <button type="button" className="bp-jretry" onClick={retry}>Try again</button>
        </div>
      )}
      {shown.map((job) => {
        const stale = isStale(job);
        const lost = !isTerminal(job.status) && connLost[job.id];
        // Stream dropped once (never re-streamed) but the one-shot reconcile
        // snapshot still reports the job running. We are NOT watching it live,
        // so don't spin or say "working" — say so plainly.
        const liveViewLost = !stale && !lost && !isTerminal(job.status) && !!streamDropped[job.id];
        const spinning =
          !stale && !lost && !liveViewLost && (job.status === 'queued' || job.status === 'running');
        const stateWord = stale
          ? 'stale — status unknown'
          : lost
            ? 'connection lost'
            : liveViewLost
              ? 'running (live view lost)'
              : job.cancel_requested && !isTerminal(job.status)
                ? 'canceling…'
                : STATE_WORDS[job.status];
        return (
          <div className="bp-job" key={job.id}>
            <div className="bp-jrow">
              {spinning
                ? <span className="bp-jspin" aria-hidden="true" />
                : <span className={`bp-jdot bp-${stale || lost ? 'stale' : job.status}`} aria-hidden="true" />}
              <span className="bp-jl">{jobLabel(job)}</span>
              <span className="bp-jstate">{stateWord}</span>
              <button
                type="button"
                className="bp-jdismiss"
                data-testid={`bp-jdismiss-${job.id}`}
                aria-label={`Dismiss ${jobLabel(job)}`}
                title="Dismiss"
                onClick={() => dismiss(job.id)}
              >
                ×
              </button>
            </div>
            {spinning && progress[job.id] && <div className="bp-jp">{progress[job.id]}</div>}
            {!isTerminal(job.status) && !job.cancel_requested && (
              <button
                type="button"
                className="bp-jretry bp-jcancel"
                data-testid={`bp-jcancel-${job.id}`}
                aria-label={`Cancel ${jobLabel(job)}`}
                onClick={() => void cancel(job.id)}
              >
                Cancel
              </button>
            )}
            {cancelFailed[job.id] && !isTerminal(job.status) && (
              <div className="bp-jp" role="alert">Couldn't cancel — it may still be running. Try again.</div>
            )}
            {job.status === 'failed' && job.error && <div className="bp-jp">{job.error}</div>}
          </div>
        );
      })}
      </div>
      <button
        type="button"
        className="bp-tray-toggle"
        data-testid="bp-tray-toggle"
        aria-expanded={open}
        aria-label={`Background jobs (${count})${attentionWord ? `, ${attentionWord}` : ''}${open ? ', collapse' : ', expand'}`}
        onClick={() => setOpen((o) => !o)}
      >
        {anyRunning ? (
          <span className="bp-jspin" aria-hidden="true" />
        ) : (
          <span className={`bp-jdot ${dotClass}`} aria-hidden="true" />
        )}
        <span className="bp-tray-toggle-label">
          {summary}
          {attentionWord && (
            <span className="bp-tray-toggle-status"> · {attentionWord}</span>
          )}
        </span>
        <span className="bp-tray-caret" aria-hidden="true">{open ? '▾' : '▸'}</span>
      </button>
    </div>
  );
}
