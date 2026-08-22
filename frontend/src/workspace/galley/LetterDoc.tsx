/**
 * LetterDoc (GW3 Phase 1, Task 5) — the editor's letter, read on paper.
 *
 * Not a scorecard grid: a LETTER. A dated masthead, a greeting, the editor's
 * prose (the review's `letter_md`), a column of scores with big serif numerals
 * and a "lift it" line each, then "The plan" — the review's OPEN issues as a
 * must/should/could to-do list — and a sign-off. Every prose block, score row,
 * and plan item carries a stable `data-pid` (+ `data-doc="letter"`) so Task 6's
 * selection hook can quote it; the prose/greet/sign pids are review-qualified so
 * a persisted citation can't silently point at a different review's letter.
 *
 * The markdown renderer (`inline` / `toBlocks` / `LetterBlocks`) lives in the
 * shared `letterMd` module — Phase 3's letter card consumes the same one.
 *
 * Colorblind-safe severity: a plan item's rank shows as an UPPERCASE word label
 * (MUST / SHOULD / COULD) beside a token-colored marker — meaning never rides on
 * hue alone.
 */
import { useEffect, useMemo, useState } from 'react';
import type { IssueSeverity, ReviewDetail } from '../api';
import { listCalibrationRules } from '../api';
import { renderLetterBlocks, toBlocks } from './letterMd';

export interface LetterDocProps {
  review: ReviewDetail | null;
  loading: boolean;
  error: string | null;
  /** Re-run the review load (the error state's Retry). Owned by WorkspacePage. */
  onRetry?: () => void;
}

/** Title-case a snake_case dimension id (`structure_tension` → `Structure Tension`). */
function formatDimension(dimension: string): string {
  return dimension
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}

// A rule chip shows the LAST 6 chars of a long id — Mongo ObjectId PREFIXES
// share timestamp bytes across a seed batch, so the distinctive part is the
// suffix; the full id (or its text) lives in the hover title. Short ids show whole.
const chipLabel = (id: string): string => (id.length > 8 ? id.slice(-6) : id);

// The plan's rank order + the copy shown on each item's word-label.
const PLAN_RANKS: ReadonlyArray<Extract<IssueSeverity, 'must' | 'should' | 'could'>> = [
  'must',
  'should',
  'could',
];

export function LetterDoc({ review, loading, error, onRetry }: LetterDocProps) {
  const blocks = useMemo(() => toBlocks(review?.letter_md ?? ''), [review]);
  // The generated letter usually opens with its own "Dear writer," — only add
  // the house greeting when the md doesn't already bring one (never double it).
  const mdHasGreeting = useMemo(
    () => blocks.some((b) => /^dear\b/i.test(b.text)),
    [blocks],
  );

  // "The plan": the review's OPEN issues (anchored first, then general notes)
  // grouped by rank. Dismissed/applied issues never resurrect here (the dropped
  // ReviewRail invariant — a plan the writer has already cleared stays cleared),
  // and strengths are keepers, not to-dos, so they never enter the plan.
  const planByRank = useMemo(() => {
    const issues = review
      ? [...review.anchored, ...review.general_notes].filter((i) => i.state === 'open')
      : [];
    return PLAN_RANKS.map((rank) => ({
      rank,
      items: issues.filter((issue) => issue.severity === rank),
    })).filter((group) => group.items.length > 0);
  }, [review]);

  // "Rules that fired": the scorecard carries per-dimension `rule_ids` — the
  // house rules that informed each score. Hover-label the chips with each rule's
  // text via ONE fetch of the active rule list (not N per-id lookups), keyed
  // `_id → rule`. Gate the fetch: only when some dimension actually cites a rule.
  // A rules-fetch failure (or a deleted/deactivated rule absent from the active
  // list) degrades silently to an id-only chip — never a crash, never an empty
  // hover, never a raw error on the paper.
  const needsRules = useMemo(
    () => review?.scorecard?.some((s) => (s.rule_ids?.length ?? 0) > 0) ?? false,
    [review],
  );
  const [ruleText, setRuleText] = useState<Map<string, string>>(() => new Map());
  useEffect(() => {
    if (!needsRules) return;
    let cancelled = false;
    void (async () => {
      try {
        const rules = await listCalibrationRules();
        if (cancelled) return;
        setRuleText(new Map(rules.map((r) => [r._id, r.rule])));
      } catch {
        // Silent degrade — chips keep their id-only titles.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [needsRules]);

  if (loading) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="letter">
        <div className="bp-galley-skel" data-testid="bp-letter-loading" aria-busy="true">
          <span className="bp-skel-line bp-w-40" />
          <span className="bp-skel-line bp-w-80" />
          <span className="bp-skel-line bp-w-60" />
          <span className="bp-skel-line bp-w-80" />
        </div>
      </article>
    );
  }

  if (error) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="letter">
        <div className="bp-galley-docerror" role="alert" data-testid="bp-letter-error">
          <p className="bp-galley-docerror-lead">The letter wouldn't load.</p>
          <p className="bp-detail">{error}</p>
          {onRetry && (
            <button type="button" className="bp-ms-linkbtn" onClick={onRetry}>
              Try again
            </button>
          )}
        </div>
      </article>
    );
  }

  const hasLetter = !!review && (blocks.length > 0 || review.scorecard.length > 0);
  if (!hasLetter) {
    return (
      <article className="bp-paper bp-galley-paper" data-doc="letter">
        {/* A stable `lt-empty` pid so a blank-letter slip's "Read the letter"
            resolves HERE (just opens the doc), never a doomed scroll (review G). */}
        <div className="bp-galley-empty" data-testid="bp-letter-empty" data-pid="lt-empty" data-doc="letter">
          <span className="bp-galley-empty-big">No letter yet</span>
          <p>No letter yet. The Editor arrives at this desk in a later update.</p>
        </div>
      </article>
    );
  }

  const persona = review.persona || 'The Editor';
  // Date + time of the review. A manuscript read reads "Manuscript V{n}" (GW3.1
  // #6); a concept read (Task 8 c1 — no manuscript version) reads "Concept read"
  // instead, so the null-version fallback also covers any pre-`basis` row. Guard
  // a missing/invalid timestamp.
  const stamp = review.created_at ? new Date(review.created_at) : null;
  const dated =
    stamp && !Number.isNaN(stamp.getTime())
      ? `${stamp.toLocaleDateString(undefined, {
          year: 'numeric',
          month: 'short',
          day: 'numeric',
        })}, ${stamp.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}`
      : null;

  return (
    <article className="bp-paper bp-galley-paper bp-letter" data-doc="letter">
      <header className="bp-ms-head">
        <div className="bp-kicker">
          Editorial letter ·{' '}
          {review.basis === 'concept' || review.version_number == null
            ? 'Concept read'
            : `Manuscript V${review.version_number}`}
          {dated ? ` · ${dated}` : ''}
        </div>
        <h1>The Letter</h1>
        <div className="bp-byline">{persona}</div>
      </header>

      {!mdHasGreeting && (
        <p className="bp-letter-greet" data-pid={`lt-${review.id}-greet`} data-doc="letter">
          Dear writer,
        </p>
      )}

      {renderLetterBlocks(blocks, review.id)}

      {review.scorecard.length > 0 && (
        <div className="bp-score-list" data-testid="bp-letter-scores">
          {review.scorecard.map((score) => (
            <div
              key={score.dimension}
              className="bp-score-row"
              data-pid={`score-${score.dimension}`}
              data-doc="letter"
            >
              <div className="bp-score-n">{score.score}</div>
              <div className="bp-score-d">{formatDimension(score.dimension)}</div>
              {score.move_up && (
                <div className="bp-score-up">
                  <b>Lift it:</b> {score.move_up}
                </div>
              )}
              {score.rule_ids && score.rule_ids.length > 0 && (
                <div className="bp-score-rules">
                  <span className="bp-score-rules-label">Rules</span>
                  {score.rule_ids.map((id) => (
                    <span
                      key={id}
                      className="bp-rule-chip"
                      data-testid="bp-rule-chip"
                      title={ruleText.get(id) ?? id}
                    >
                      {chipLabel(id)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {planByRank.length > 0 && (
        <>
          <div className="bp-plan-h">The plan</div>
          {planByRank.map((group) =>
            group.items.map((issue) => (
              <div
                key={issue.id}
                className={`bp-plan-item bp-plan-${group.rank}`}
                data-pid={`plan-${issue.id}`}
                data-doc="letter"
              >
                <b className="bp-plan-sev">{group.rank}</b>
                <span>{issue.summary}</span>
              </div>
            )),
          )}
        </>
      )}

      <p className="bp-letter-sign" data-pid={`lt-${review.id}-sign`} data-doc="letter">
        — {persona}
      </p>
    </article>
  );
}
