/**
 * PitchSlip (GW3 Phase 4, "The Riff", Task 9).
 *
 * A pitch is the paper slip the riff hands up after the Editor and Writer kick a
 * span around: a short LABEL over a body of prose, offered for a single decision
 * — **Take**, **Steer…**, or **Decline**. It is a decideable slip like a
 * proposal, but its verbs and downstream are different, so it gets its own card
 * (the `riff_pitch` descriptor delegates `renderBody` here, exactly as `letter`
 * delegates to `<LetterSlip>`), self-contained over the take/decline API the way
 * `<ProposalSlip>` owns accept/decline:
 *
 *  - **Take** converts the pitch into a normal Phase-3 proposal generation job;
 *    the resulting proposal slip streams in like any other (the parent drives it
 *    via `onPitchTaken`). The pitch collapses to a "taken" receipt with a
 *    "view proposal →" jump once its `proposal_seq` is known (persisted).
 *  - **Steer…** delegates UP (`onSteerPitch`) — the one-line steer input lives on
 *    the whole riff GROUP (a steer restarts the exchange), not on one slip.
 *  - **Decline** flips the pitch to `declined` (honest receipt, no manuscript
 *    touch).
 *
 * Single-decision, server-authoritative: a decision is set only after the server
 * confirms (or a 409 tells us the authoritative state via `pitchConflictState`),
 * so a lost race can never leave the slip claiming an outcome the server didn't
 * record. CVD discipline (the writer is red-green colourblind): every settled
 * state carries a TEXT label + a glyph + a border-STYLE, never hue alone.
 */
import { useState } from 'react';

import {
  takePitch,
  declinePitch,
  pitchConflictState,
  errText,
  type TableTurn,
  type RiffPitchPayload,
  type RiffState,
} from '../api';
import type { LiveTableTurn } from './useTableStream';

/** A settled pitch outcome (the pending state resolves to exactly one of these). */
type DecidedPitch = 'taken' | 'declined' | 'superseded';

export interface PitchSlipProps {
  turn: TableTurn | LiveTableTurn;
  projectId: string;
  /** A Take submitted a proposal job — the parent drives its stream (like a revise). */
  onPitchTaken?: (jobId: string) => void;
  /**
   * A Take whose draft job failed to START (the response's `job_id` was null but
   * the take DID land) — the parent arms its stalled-retry banner on the pitch's
   * turn seq (B2). Without this the pitch is terminally "taken" with no reachable
   * retry and a receipt that reads "drafting…" forever.
   */
  onPitchStalled?: (turnSeq: number) => void;
  /** Steer… — delegate up: open the riff GROUP's one-line steer input for this root. */
  onSteerPitch?: (rootSeq: number) => void;
  /** "view proposal →" — jump the thread to the generated proposal turn's seq. */
  onGotoProposal?: (seq: number) => void;
}

/** The receipt's lead copy + glyph per settled state (text carries the meaning). */
function receiptCopyFor(state: DecidedPitch): { glyph: string; lead: string } {
  switch (state) {
    case 'taken':
      return { glyph: '✓', lead: 'Taken — the Writer is drafting it' };
    case 'declined':
      return { glyph: '✕', lead: 'Declined — left on the table' };
    case 'superseded':
      return { glyph: '↻', lead: 'Set aside — the riff moved on' };
  }
}

function PitchSlipComponent({
  turn,
  projectId,
  onPitchTaken,
  onPitchStalled,
  onSteerPitch,
  onGotoProposal,
}: PitchSlipProps): React.ReactElement {
  const payload = (turn.payload ?? {}) as RiffPitchPayload;
  const seq = turn.seq;
  const label = payload.label ?? '';
  // The pitch prose rides on the turn's text; `payload.text` is the same body
  // (belt-and-braces for a row persisted before the text mirror landed).
  const body = turn.text || payload.text || '';
  const rootSeq = typeof payload.reply_to === 'number' ? payload.reply_to : null;
  const proposalSeq = typeof payload.proposal_seq === 'number' ? payload.proposal_seq : null;

  // The decided state is ALWAYS the server's — never optimistic. Seed it from the
  // persisted payload so a decided pitch rehydrates straight into its receipt.
  const persistedDecided: DecidedPitch | null =
    payload.state === 'taken' || payload.state === 'declined' || payload.state === 'superseded'
      ? payload.state
      : null;
  const [decision, setDecision] = useState<DecidedPitch | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // True when THIS session's Take landed but its draft job never started (null
  // job_id): the pitch is taken, but nothing is drafting — the receipt must say
  // so honestly rather than claim "the Writer is drafting it" forever (B2).
  const [stalled, setStalled] = useState(false);

  const decided: DecidedPitch | null = decision ?? persistedDecided;

  // Settle from the AUTHORITATIVE state a 409 carried (someone decided the pitch,
  // or a turn is in flight) — never for a `pending` conflict (not a decided
  // outcome). Returns true when it settled.
  const settleFromConflict = (err: unknown): boolean => {
    const st: RiffState | null = pitchConflictState(err);
    if (st === 'taken' || st === 'declined' || st === 'superseded') {
      setDecision(st);
      return true;
    }
    return false;
  };

  const doTake = () => {
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        // The backend returns the pitch's own turn seq (`turn_seq`) alongside the
        // draft `job_id`; on a null job_id (the draft couldn't submit) we hand
        // that seq up so the pane can offer a retry (B2) — never a dead end.
        const res = await takePitch(projectId, seq);
        const jobId = res.job_id;
        const turnSeq = (res as { turn_seq?: number | null }).turn_seq ?? null;
        setDecision('taken');
        if (jobId) {
          onPitchTaken?.(jobId);
        } else {
          setStalled(true);
          if (turnSeq != null) onPitchStalled?.(turnSeq);
        }
      } catch (err) {
        if (!settleFromConflict(err)) setError(errText(err, 'Could not take the pitch'));
      } finally {
        setBusy(false);
      }
    })();
  };

  const doDecline = () => {
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        await declinePitch(projectId, seq);
        setDecision('declined');
      } catch (err) {
        if (!settleFromConflict(err)) setError(errText(err, 'Could not decline the pitch'));
      } finally {
        setBusy(false);
      }
    })();
  };

  const errorNote = error && (
    <p className="bp-slip-error" data-testid="bp-slip-error" role="alert">
      {error}
    </p>
  );

  // ---- decided → a receipt line ------------------------------------------
  if (decided) {
    const receipt = receiptCopyFor(decided);
    const { glyph } = receipt;
    // B2: a Take whose draft never started (null job_id, no proposal yet) must
    // not claim "the Writer is drafting it" forever — say so honestly.
    const lead =
      decided === 'taken' && proposalSeq === null && stalled
        ? 'Taken — the draft will start when the table’s free'
        : receipt.lead;
    return (
      <div
        className={`bp-slip-receipt bp-slip-receipt--${decided === 'taken' ? 'taken' : decided}`}
        data-testid="bp-pitch-receipt"
        data-state={decided}
      >
        <div className="bp-slip-receipt-line">
          <span className="bp-slip-receipt-glyph" aria-hidden="true">{glyph}</span>
          <span className="bp-slip-receipt-text">{lead}</span>
          {label && <span className="bp-slip-receipt-meta">{label}</span>}
          {decided === 'taken' && proposalSeq !== null && (
            <button
              type="button"
              className="bp-pitch-viewprop"
              data-testid="bp-pitch-viewprop"
              onClick={() => onGotoProposal?.(proposalSeq)}
            >
              view proposal →
            </button>
          )}
        </div>
      </div>
    );
  }

  // ---- pending → the card with live actions ------------------------------
  return (
    <div className="bp-slip bp-slip--pitch" data-testid="bp-pitch-slip" data-kind="riff_pitch" data-state="pending">
      <div className="bp-slip-head">
        <span className="bp-slip-tag">Pitch</span>
        {label && <span className="bp-slip-sub">{label}</span>}
      </div>
      <div className="bp-slip-diff bp-slip-pitch-body" data-testid="bp-pitch-body">
        {body}
      </div>
      <div className="bp-slip-actions">
        <button
          type="button"
          className="bp-slip-btn bp-slip-btn--primary"
          data-testid="bp-pitch-take"
          onClick={doTake}
          disabled={busy}
        >
          Take
        </button>
        <button
          type="button"
          className="bp-slip-btn"
          data-testid="bp-pitch-steer"
          onClick={() => rootSeq !== null && onSteerPitch?.(rootSeq)}
          disabled={busy || rootSeq === null}
        >
          {/* The user's turn in the Editor→Writer→User riff loop (GW3.1 #3):
              this opens the reply input and starts the next round. */}
          Your turn…
        </button>
        <button
          type="button"
          className="bp-slip-btn"
          data-testid="bp-pitch-decline"
          onClick={doDecline}
          disabled={busy}
        >
          Decline
        </button>
      </div>
      {errorNote}
    </div>
  );
}

export const PitchSlip = PitchSlipComponent;
