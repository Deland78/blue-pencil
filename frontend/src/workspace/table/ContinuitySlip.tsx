/**
 * ContinuitySlip (GW 3.4 canon crosscheck, Task 7) — a crosscheck result handed
 * across the table, on paper.
 *
 * A `continuity` turn is a read-only paper slip: the writer asked "does this one
 * canon fact contradict my story?", the continuity gate ran scoped to that fact,
 * and the answer lands here. Unlike the galley ContinuityDoc (which fetches the
 * newest expand job's report), this renders STRAIGHT from the turn payload —
 * exactly the LetterSlip precedent, which renders its card from the turn payload
 * rather than a mount fetch. Nothing to decide, so it carries no action buttons.
 *
 * It MIRRORS ContinuityDoc's body: a per-flag row (the editor's explanation, the
 * canon fact, the draft quote) grouped into WORD-labeled sections — **Conflicts**
 * (still-open flags) and **Your call** (ambiguous). Colourblind-safe: the section
 * meaning is the word label; the left-rule hue (red / amber) is only ever a
 * redundant second signal. A clean run shows a teal receipt line; a skipped run
 * (not enough story yet / the fact left canon) says so plainly.
 */
import type { ContinuityFlag, ContinuityTurnPayload, TableTurn } from '../api';
import type { LiveTableTurn } from './useTableStream';

export interface ContinuitySlipProps {
  turn: TableTurn | LiveTableTurn;
  /** Reserved parity with the other slips (unused — the slip needs no project call). */
  projectId: string;
  /** Optional: flash the fact in the galley Canon Book (its row is a `canon` pid). */
  onGotoCite?: (doc: string, refId: string) => void;
}

/** The short word shown in the slip head's sub — the outcome at a glance. The
 *  `conflicts` outcome fires on clear OR ambiguous flags, so the sub is resolved
 *  dynamically (below): an ambiguous-only result reads "your call", never the
 *  overstated "conflict found". */
const OUTCOME_SUB: Record<ContinuityTurnPayload['outcome'], string> = {
  conflicts: 'conflict found',
  clean: 'clean',
  skipped_short: 'skipped',
  skipped_gone: 'skipped',
};

/**
 * One flagged contradiction, mirroring ContinuityDoc's FlagRow: the editor's
 * explanation, then the canon fact and the draft quote as quiet mono lines. The
 * canon line is a jump-to-the-book button when `onGotoCite` is wired — never a
 * decision, just a way to open the fact in the Canon Book.
 */
function FlagRow({
  flag,
  onGotoCite,
}: {
  flag: ContinuityFlag;
  onGotoCite?: (doc: string, refId: string) => void;
}) {
  return (
    <li className="bp-continuity-fact">
      <span className="bp-continuity-note">{flag.explanation}</span>
      {flag.fact_text &&
        (onGotoCite ? (
          <button
            type="button"
            className="bp-continuity-quote bp-continuity-quote-btn"
            onClick={() => onGotoCite('canon', flag.fact_id)}
            aria-label="Find this fact in the canon book"
          >
            canon: {flag.fact_text}
          </button>
        ) : (
          <span className="bp-continuity-quote">canon: {flag.fact_text}</span>
        ))}
      {flag.draft_quote && (
        <span className="bp-continuity-quote">draft: “{flag.draft_quote}”</span>
      )}
    </li>
  );
}

export function ContinuitySlip({ turn, onGotoCite }: ContinuitySlipProps): React.ReactElement {
  const payload = turn.payload as ContinuityTurnPayload | undefined;
  const outcome = payload?.outcome ?? 'clean';
  const factText = payload?.fact_text?.trim() ?? '';
  const flags = payload?.report?.flags ?? [];
  const ambiguous = payload?.report?.ambiguous ?? [];
  const isSkipped = outcome === 'skipped_short' || outcome === 'skipped_gone';
  // An ambiguous-ONLY result is a "your call", not a confirmed contradiction —
  // the head must not overstate it as "conflict found".
  const sub =
    outcome === 'conflicts' && flags.length === 0 ? 'your call' : OUTCOME_SUB[outcome];

  return (
    <div
      className="bp-slip bp-slip--continuity"
      data-testid="bp-slip-continuity"
      data-kind="continuity"
      data-state="posted"
    >
      <div className="bp-slip-head">
        <span className="bp-slip-tag">Continuity</span>
        <span className="bp-slip-sub">{sub}</span>
      </div>

      <div className="bp-slip-continuity-body bp-continuity-doc">
        {factText && (
          <p className="bp-slip-continuity-checked">
            <span className="bp-slip-continuity-checked-label">Crosschecked</span> {factText}
          </p>
        )}

        {outcome === 'clean' && (
          <p className="bp-continuity-clean" data-testid="bp-continuity-slip-clean">
            No contradictions — the fact holds against the story.
          </p>
        )}

        {isSkipped && (
          <p className="bp-slip-continuity-skip" data-testid="bp-continuity-slip-skipped">
            {outcome === 'skipped_short'
              ? 'Not enough story to check yet — write more, then crosscheck again.'
              : 'That fact is no longer in canon — nothing to check.'}
          </p>
        )}

        {outcome === 'conflicts' && (
          <>
            {flags.length > 0 && (
              <section className="bp-continuity-doc-section">
                <div className="bp-continuity-doc-label bp-continuity-doc-label-open">Conflicts</div>
                <ul className="bp-continuity-list">
                  {flags.map((f, i) => (
                    // A single-fact crosscheck can flag several passages, all with
                    // the SAME fact_id — the index disambiguates the key.
                    <FlagRow key={`${f.fact_id}-${i}`} flag={f} onGotoCite={onGotoCite} />
                  ))}
                </ul>
              </section>
            )}
            {ambiguous.length > 0 && (
              <section className="bp-continuity-doc-section">
                <div className="bp-continuity-doc-label bp-continuity-doc-label-call">Your call</div>
                <ul className="bp-continuity-list">
                  {ambiguous.map((f, i) => (
                    <FlagRow key={`${f.fact_id}-${i}`} flag={f} onGotoCite={onGotoCite} />
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
      </div>
    </div>
  );
}
