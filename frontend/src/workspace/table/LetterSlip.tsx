/**
 * LetterSlip (GW3 Phase 3, "The Slips", Task 7) — the editor's-letter delivery
 * card, handed across the table.
 *
 * A `letter` turn is a paper slip like the others, but it carries only a
 * `review_id`: the letter's prose, scores, and plan live on the review. So the
 * card fetches that review once (on mount — the opening excerpt needs the
 * `letter_md`), then reads like the top of a letter left on the desk:
 *
 *  - an OPENING EXCERPT (the letter's hook — first substantive paragraph),
 *    rendered through the SHARED `letterMd` helpers so the card and the galley
 *    LetterDoc can't drift, plus a one-line count of the plan (Must/Should/Could);
 *  - "Read the letter →" — jumps the galley to the full Letter doc (the existing
 *    onGotoCite('letter', <pid>) plumbing, targeting the letter's first block);
 *  - an EXPANDABLE scores + plan section — the scorecard rows and the open
 *    issues as Must/Should/Could notes; each note jumps to ITS span (the
 *    manuscript block it's anchored to, or its `plan-{issue_id}` pid in the
 *    letter when it carries no anchor).
 *
 * Honest states (no dead controls, no spinner-forever): a loading skeleton, an
 * error with Retry, and an empty "the letter came back blank" note. The card is
 * READ-ONLY — a letter is delivered, not decided — so it carries no Accept/Reject.
 *
 * CVD discipline (the writer is red-green colourblind): a plan note's rank shows
 * as an UPPERCASE word label (MUST / SHOULD / COULD) beside a token-colored
 * marker — meaning never rides on hue alone.
 */
import { useEffect, useMemo, useState } from 'react';

import {
  getReview,
  errText,
  type ReviewDetail,
  type Issue,
  type IssueSeverity,
  type LetterPayload,
  type TableTurn,
} from '../api';
import type { LiveTableTurn } from './useTableStream';
import { toBlocks, inline } from '../galley/letterMd';
import { DismissAffordance } from './DismissAffordance';

export interface LetterSlipProps {
  turn: TableTurn | LiveTableTurn;
  projectId: string;
  /** Jump + flash the galley to a cited fragment (the letter, or a manuscript span). */
  onGotoCite?: (doc: string, refId: string) => void;
}

/** The plan's rank order + the copy each note's word-label carries. */
const PLAN_RANKS: ReadonlyArray<Extract<IssueSeverity, 'must' | 'should' | 'could'>> = [
  'must',
  'should',
  'could',
];

/** Title-case a snake_case dimension id (`structure_tension` → `Structure Tension`). */
function formatDimension(dimension: string): string {
  return dimension
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}

/**
 * The letter's opening HOOK: the first substantive paragraph, skipping a bare
 * "Dear writer," greeting (the excerpt should be the editor's read, not the
 * salutation). Falls back to the first paragraph, then to empty.
 */
function letterHook(letterMd: string): string {
  const paras = toBlocks(letterMd).filter((b) => b.kind === 'para');
  const hook = paras.find((b) => !/^dear\b/i.test(b.text.trim())) ?? paras[0];
  return hook?.text ?? '';
}

/** The pid of the letter's first rendered block — the "Read the letter" target. */
function letterTopPid(review: ReviewDetail): string | null {
  const hasBlocks = toBlocks(review.letter_md ?? '').length > 0;
  if (hasBlocks) return `lt-${review.id}-open-0`;
  if (review.scorecard.length > 0) return `score-${review.scorecard[0].dimension}`;
  return null;
}

/** Severity render order for the payload-first count line (word labels, not hue). */
const COUNT_ORDER: ReadonlyArray<Extract<IssueSeverity, 'must' | 'should' | 'could' | 'strength'>> = [
  'must',
  'should',
  'could',
  'strength',
];

export function LetterSlip({ turn, projectId, onGotoCite }: LetterSlipProps): React.ReactElement {
  const payload = turn.payload as LetterPayload | undefined;
  const reviewId = payload?.review_id;
  // Payload-first (review G): a letter turn now carries its hook + note counts,
  // so the card renders WITHOUT a mount fetch. Legacy turns (hook absent) keep
  // the fetch-on-mount behaviour.
  const payloadHook = typeof payload?.hook === 'string' ? payload.hook.trim() : '';
  const noteCounts = payload?.note_counts;
  const hasPayloadCard = payloadHook.length > 0;

  const [review, setReview] = useState<ReviewDetail | null>(null);
  // Legacy letters spin on mount; payload-first letters render immediately and
  // only fetch (the scores + plan) on Expand.
  const [loading, setLoading] = useState<boolean>(Boolean(reviewId) && !hasPayloadCard);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  // Phase 5 (DM1): the delivered letter turn is dismissable (informational).
  // `dismissed` is RENDER-DERIVED (Fix G) — it ORs the persisted payload state
  // with a local optimistic flag, so a letter dismissed elsewhere (another tab
  // / a refetch) stops showing a live Dismiss control on the next render
  // rather than needing a remount.
  const payloadDismissed =
    (turn.payload as { state?: string } | undefined)?.state === 'dismissed';
  const [locallyDismissed, setLocallyDismissed] = useState(false);
  const dismissed = payloadDismissed || locallyDismissed;

  // Fetch the review ONCE, when it's actually needed: on mount for a legacy
  // letter, or on Expand for a payload-first one (the scores + plan live on it).
  const wantReview = Boolean(reviewId) && (!hasPayloadCard || expanded);
  useEffect(() => {
    if (!reviewId || !wantReview || review) return;
    let active = true;
    setLoading(true);
    setError(null);
    void (async () => {
      try {
        const detail = await getReview(projectId, reviewId);
        if (active) setReview(detail);
      } catch (err) {
        if (active) setError(errText(err, "The letter couldn't be loaded."));
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [projectId, reviewId, wantReview, review, reloadKey]);

  // The plan: the review's OPEN issues (anchored first, then general notes),
  // grouped by rank — the same selection the galley LetterDoc makes.
  const planByRank = useMemo(() => {
    const issues: Issue[] = review
      ? [...review.anchored, ...review.general_notes].filter((i) => i.state === 'open')
      : [];
    return PLAN_RANKS.map((rank) => ({
      rank,
      items: issues.filter((issue) => issue.severity === rank),
    })).filter((group) => group.items.length > 0);
  }, [review]);

  const planCount = useMemo(
    () => planByRank.map((g) => `${g.items.length} ${g.rank[0].toUpperCase()}${g.rank.slice(1)}`),
    [planByRank],
  );

  const hook = useMemo(() => (review ? letterHook(review.letter_md ?? '') : ''), [review]);

  // A plan note jumps to ITS span: the manuscript block it's anchored to when it
  // has one, otherwise its own plan item in the letter (a general note with no
  // anchor). Mirrors the prototype's jump-to-the-margin gesture.
  const jumpToNote = (issue: Issue): void => {
    const blockId = issue.anchor?.block_id;
    if (blockId) onGotoCite?.('manuscript', blockId);
    else onGotoCite?.('letter', `plan-${issue.id}`);
  };

  // ---- head (shared across states) ----------------------------------------
  // Fix J: the Dismiss control shows ONLY on a delivered card — the loading
  // and error skeletons pass `showDismiss=false` so "Dismiss" never sits
  // beside "reading back the letter…" (or an error card) for a letter the
  // writer hasn't actually seen yet.
  const renderHead = (showDismiss: boolean) => (
    <div className="bp-slip-head bp-slip-head--red">
      <span className="bp-slip-tag">Editorial letter</span>
      <span className="bp-slip-sub">{dismissed ? '' : 'delivered'}</span>
      {showDismiss && (
        <DismissAffordance
          projectId={projectId}
          seq={turn.seq}
          dismissed={dismissed}
          onDismissed={() => setLocallyDismissed(true)}
        />
      )}
    </div>
  );

  // The three mount-fetch states below are the LEGACY path (no payload card).
  // A payload-first card renders immediately and folds loading/error INTO its
  // expandable section (below), so the hook is never replaced by a skeleton.

  // ---- loading -------------------------------------------------------------
  if (loading && !hasPayloadCard) {
    return (
      <div className="bp-slip bp-slip--letter" data-testid="bp-slip-letter" data-kind="letter" data-state="loading">
        {renderHead(false)}
        <div className="bp-ls-loading" data-testid="bp-letter-slip-loading" role="status" aria-busy="true">
          <span className="bp-slip-drafting-dot" />
          <span className="bp-slip-drafting-dot" />
          <span className="bp-slip-drafting-dot" />
          <span className="bp-slip-drafting-label">reading back the letter…</span>
        </div>
      </div>
    );
  }

  // ---- error ---------------------------------------------------------------
  if (error && !hasPayloadCard) {
    return (
      <div className="bp-slip bp-slip--letter" data-testid="bp-slip-letter" data-kind="letter" data-state="error">
        {renderHead(false)}
        <div className="bp-ls-error" data-testid="bp-letter-slip-error" role="alert">
          <p className="bp-ls-error-lead">The letter wouldn’t load.</p>
          <p className="bp-slip-error">{error}</p>
          <div className="bp-slip-actions">
            <button
              type="button"
              className="bp-slip-btn"
              data-testid="bp-letter-slip-retry"
              onClick={() => setReloadKey((k) => k + 1)}
            >
              Try again
            </button>
          </div>
        </div>
      </div>
    );
  }

  // ---- empty (no review, or a blank letter) --------------------------------
  const hasLetter =
    review && ((review.letter_md ?? '').trim().length > 0 || review.scorecard.length > 0);
  if (!hasPayloadCard && !hasLetter) {
    return (
      <div className="bp-slip bp-slip--letter" data-testid="bp-slip-letter" data-kind="letter" data-state="empty">
        {renderHead(true)}
        <div className="bp-ls-open" data-testid="bp-letter-slip-empty">
          The editor left a letter — open it from the galley.
          {onGotoCite && (
            // A blank letter has no prose/score pid to scroll to — this just
            // OPENS the galley Letter doc (its empty-state node carries `lt-empty`),
            // never a scroll-to-pid promise that can't resolve (review G).
            <button
              type="button"
              className="bp-ls-read"
              data-testid="bp-ls-read"
              onClick={() => onGotoCite('letter', 'lt-empty')}
            >
              Read the letter →
            </button>
          )}
        </div>
      </div>
    );
  }

  // ---- payload-first delivered card (review G) -----------------------------
  // Renders from the turn payload (hook + note counts) with NO mount fetch; the
  // scores + plan fetch lazily on Expand.
  if (hasPayloadCard) {
    const payloadCounts = noteCounts
      ? COUNT_ORDER.filter((sev) => (noteCounts[sev] ?? 0) > 0).map((sev) => ({
          sev,
          n: noteCounts[sev] as number,
        }))
      : [];
    return (
      <div className={`bp-slip bp-slip--letter${dismissed ? ' bp-slip--dismissed' : ''}`} data-testid="bp-slip-letter" data-kind="letter" data-state="delivered">
        {renderHead(true)}

        <div className="bp-ls-open" data-testid="bp-ls-open">
          <span className="bp-ls-hook">“{inline(payloadHook)}”</span>
          {payloadCounts.length > 0 && (
            <span className="bp-ls-count" data-testid="bp-ls-count">
              {' '}—{' '}
              {payloadCounts.map((c, i) => (
                <span key={c.sev} className={`bp-ls-sev bp-ls-sev--${c.sev}`}>
                  {i > 0 ? ' · ' : ''}
                  {c.n} {c.sev}
                </span>
              ))}
              .
            </span>
          )}
          {reviewId && (
            <button
              type="button"
              className="bp-ls-read"
              data-testid="bp-ls-read"
              onClick={() => onGotoCite?.('letter', `lt-${reviewId}-open-0`)}
            >
              Read the letter →
            </button>
          )}
        </div>

        {expanded && (
          <div className="bp-ls-scores" data-testid="bp-ls-scores">
            {loading && (
              <div className="bp-ls-loading" data-testid="bp-letter-slip-loading" role="status" aria-busy="true">
                <span className="bp-slip-drafting-dot" />
                <span className="bp-slip-drafting-dot" />
                <span className="bp-slip-drafting-dot" />
                <span className="bp-slip-drafting-label">reading back the letter…</span>
              </div>
            )}
            {error && (
              <div className="bp-ls-error" data-testid="bp-letter-slip-error" role="alert">
                <p className="bp-slip-error">{error}</p>
                <div className="bp-slip-actions">
                  <button
                    type="button"
                    className="bp-slip-btn"
                    data-testid="bp-letter-slip-retry"
                    onClick={() => setReloadKey((k) => k + 1)}
                  >
                    Try again
                  </button>
                </div>
              </div>
            )}
            {review && (
              <>
                {review.scorecard.map((score) => (
                  <div key={score.dimension} className="bp-ls-score">
                    <div className="bp-ls-n">{score.score}</div>
                    <div className="bp-ls-d">{formatDimension(score.dimension)}</div>
                    {score.move_up && <div className="bp-ls-up">{score.move_up}</div>}
                  </div>
                ))}
                {planByRank.length > 0 && (
                  <div className="bp-ls-plan" data-testid="bp-ls-plan">
                    {planByRank.map((group) =>
                      group.items.map((issue) => (
                        <button
                          key={issue.id}
                          type="button"
                          className={`bp-ls-note bp-ls-note--${group.rank}`}
                          data-testid="bp-ls-note"
                          data-issue={issue.id}
                          onClick={() => jumpToNote(issue)}
                        >
                          <b className="bp-ls-note-sev">{group.rank}</b>
                          <span>{issue.summary}</span>
                        </button>
                      )),
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        )}

        <button
          type="button"
          className="bp-ls-toggle"
          data-testid="bp-ls-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? 'Collapse ▴' : 'Expand scores & the plan ▾'}
        </button>
      </div>
    );
  }

  // On the legacy path, `hasLetter` truthy ⇒ `review` is non-null; this guard
  // makes that explicit for the type checker (unreachable at runtime here).
  if (!review) return <div className="bp-slip bp-slip--letter" data-kind="letter" />;
  const topPid = letterTopPid(review);

  // ---- the delivered card (legacy: hook + counts from the fetched review) --
  return (
    <div className="bp-slip bp-slip--letter" data-testid="bp-slip-letter" data-kind="letter" data-state="delivered">
      {renderHead(true)}

      <div className="bp-ls-open" data-testid="bp-ls-open">
        {hook && <span className="bp-ls-hook">“{inline(hook)}”</span>}
        {planCount.length > 0 && (
          <span className="bp-ls-count">
            {' '}— {planCount.join(' · ')}.
          </span>
        )}
        <button
          type="button"
          className="bp-ls-read"
          data-testid="bp-ls-read"
          onClick={() => topPid && onGotoCite?.('letter', topPid)}
        >
          Read the letter →
        </button>
      </div>

      {expanded && (
        <div className="bp-ls-scores" data-testid="bp-ls-scores">
          {review.scorecard.map((score) => (
            <div key={score.dimension} className="bp-ls-score">
              <div className="bp-ls-n">{score.score}</div>
              <div className="bp-ls-d">{formatDimension(score.dimension)}</div>
              {score.move_up && <div className="bp-ls-up">{score.move_up}</div>}
            </div>
          ))}
          {planByRank.length > 0 && (
            <div className="bp-ls-plan" data-testid="bp-ls-plan">
              {planByRank.map((group) =>
                group.items.map((issue) => (
                  <button
                    key={issue.id}
                    type="button"
                    className={`bp-ls-note bp-ls-note--${group.rank}`}
                    data-testid="bp-ls-note"
                    data-issue={issue.id}
                    onClick={() => jumpToNote(issue)}
                  >
                    <b className="bp-ls-note-sev">{group.rank}</b>
                    <span>{issue.summary}</span>
                  </button>
                )),
              )}
            </div>
          )}
        </div>
      )}

      <button
        type="button"
        className="bp-ls-toggle"
        data-testid="bp-ls-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
      >
        {expanded ? 'Collapse ▴' : 'Expand scores & the plan ▾'}
      </button>
    </div>
  );
}
