/**
 * ContinuityDoc (GW3 Phase 1, Task 5 — fix round) — the continuity read, on paper.
 *
 * The continuity gate's report as a document: what it checked, what it repaired,
 * what stays open against canon, and what it left for the writer to call.
 *
 * REAL data source (verified against the backend): continuity reports persist
 * ONLY on `story.expand` job results — story_expand.py writes
 * `result["continuity"]` (the ExpandResult shape). Reviews never carry one.
 * So this doc reads `listJobs(projectId)` and renders the NEWEST
 * successfully-finished expand job's report; a project with no expand runs
 * shows the honest empty state. Every fact row carries a stable `data-pid`
 * (+ `data-doc="continuity"`) for the selection hook.
 *
 * Colorblind-safe: each section is titled in words (Repaired / Still open / Your
 * call) and its rows carry a left-rule whose color is only ever a redundant
 * second signal to that word label.
 */
import {
  listJobs,
  type ContinuityFlag,
  type ContinuityReport,
  type Job,
} from '../api';
import { useGalleyDoc } from './useGalleyDoc';

export interface ContinuityDocProps {
  projectId: string;
}

/**
 * Narrow a Job's `result: unknown` down to the ContinuityReport it may carry.
 * Every field the renderer touches is checked — a malformed/legacy result is
 * skipped (null), never crashed on.
 */
function extractContinuity(result: unknown): ContinuityReport | null {
  if (!result || typeof result !== 'object') return null;
  const candidate = (result as { continuity?: unknown }).continuity;
  if (!candidate || typeof candidate !== 'object') return null;
  const report = candidate as Partial<ContinuityReport>;
  if (
    typeof report.facts_checked !== 'number' ||
    !Array.isArray(report.flags) ||
    !Array.isArray(report.repairs_applied) ||
    !Array.isArray(report.ambiguous)
  ) {
    return null;
  }
  return report as ContinuityReport;
}

/**
 * The newest successfully-finished story.expand job's continuity report, or
 * null when the project has none. `listJobs` returns newest-first, but we sort
 * defensively by `created_at` (missing dates sink to the end) rather than
 * trusting response order.
 */
function latestReport(jobs: Job[]): ContinuityReport | null {
  const candidates = jobs
    .filter((job) => job.type === 'story.expand' && job.status === 'done')
    .sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''));
  for (const job of candidates) {
    const report = extractContinuity(job.result);
    if (report) return report;
  }
  return null;
}

/**
 * The galley-doc fetcher: ask the backend for just the newest DONE story.expand
 * job (limit 1, newest-first per contract), then take its continuity report.
 * `latestReport` still filters + sorts defensively, so this stays correct even
 * if the backend ignores the params.
 */
async function fetchLatestReport(projectId: string): Promise<ContinuityReport | null> {
  return latestReport(
    await listJobs(projectId, { jobType: 'story.expand', status: 'done', limit: 1 }),
  );
}

function FlagRow({ flag, pid }: { flag: ContinuityFlag; pid: string }) {
  return (
    <li className="bp-continuity-fact" data-pid={pid} data-doc="continuity">
      <span className="bp-continuity-note">{flag.explanation}</span>
      {flag.fact_text && (
        <span className="bp-continuity-quote">canon: {flag.fact_text}</span>
      )}
      {flag.draft_quote && (
        <span className="bp-continuity-quote">draft: “{flag.draft_quote}”</span>
      )}
    </li>
  );
}

export function ContinuityDoc({ projectId }: ContinuityDocProps) {
  // Per-request project guard (Group A): the newest expand job's report for the
  // CURRENT project only — a slow listJobs(A) can never commit into B.
  const {
    data: report,
    loading,
    error,
    retry,
  } = useGalleyDoc(projectId, fetchLatestReport);

  if (loading) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="continuity">
        <div className="bp-galley-skel" data-testid="bp-continuity-loading" aria-busy="true">
          <span className="bp-skel-line bp-w-40" />
          <span className="bp-skel-line bp-w-80" />
          <span className="bp-skel-line bp-w-60" />
        </div>
      </article>
    );
  }

  if (error) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="continuity">
        <div className="bp-galley-docerror" role="alert" data-testid="bp-continuity-error">
          <p className="bp-galley-docerror-lead">The continuity report wouldn't load.</p>
          <p className="bp-detail">{error}</p>
          <button type="button" className="bp-ms-linkbtn" onClick={retry}>
            Try again
          </button>
        </div>
      </article>
    );
  }

  if (!report) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="continuity">
        <div className="bp-galley-empty" data-testid="bp-continuity-empty">
          <span className="bp-galley-empty-big">Nothing to check yet</span>
          <p>
            Nothing to check yet. Continuity reports arrive with the Writer's
            expansions, in a later update.
          </p>
        </div>
      </article>
    );
  }

  const clean =
    report.flags.length === 0 &&
    report.repairs_applied.length === 0 &&
    report.ambiguous.length === 0;

  return (
    <article className="bp-paper bp-galley-paper bp-continuity-doc" data-doc="continuity">
      <header className="bp-ms-head">
        <div className="bp-kicker">
          Continuity · {report.facts_checked}{' '}
          {report.facts_checked === 1 ? 'fact checked' : 'facts checked'}
        </div>
        <h1>Continuity</h1>
      </header>

      {clean && (
        <p className="bp-continuity-clean" data-testid="bp-continuity-clean">
          No contradictions — the draft holds against canon.
        </p>
      )}

      {report.repairs_applied.length > 0 && (
        <section className="bp-continuity-doc-section">
          <div className="bp-continuity-doc-label bp-continuity-doc-label-repair">
            Repaired
          </div>
          <ul className="bp-continuity-list">
            {report.repairs_applied.map((text, i) => (
              <li
                key={i}
                className="bp-continuity-fact bp-continuity-fact-repair"
                data-pid={`repair-${i}`}
                data-doc="continuity"
              >
                <span className="bp-continuity-note">{text}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {report.flags.length > 0 && (
        <section className="bp-continuity-doc-section">
          <div className="bp-continuity-doc-label bp-continuity-doc-label-open">
            Still open
          </div>
          <ul className="bp-continuity-list">
            {report.flags.map((flag, i) => (
              <FlagRow key={flag.fact_id || i} flag={flag} pid={`flag-${flag.fact_id || i}`} />
            ))}
          </ul>
        </section>
      )}

      {report.ambiguous.length > 0 && (
        <section className="bp-continuity-doc-section">
          <div className="bp-continuity-doc-label bp-continuity-doc-label-call">
            Your call
          </div>
          <ul className="bp-continuity-list">
            {report.ambiguous.map((flag, i) => (
              <FlagRow
                key={flag.fact_id || i}
                flag={flag}
                pid={`ambiguous-${flag.fact_id || i}`}
              />
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}
