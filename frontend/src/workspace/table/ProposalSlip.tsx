/**
 * ProposalSlip (GW3 Phase 3, "The Slips", Task 6; refactored to a per-kind
 * descriptor shell in Phase 4, Task 4 — R4).
 *
 * A paper slip passed across the table — a card the Editor/Writer hands the
 * author for a single decision. One component generalized over the typed
 * slip payloads a persisted turn can carry. The per-kind differences (head
 * tag, body content, action buttons, terminal-state/receipt copy) now live in
 * `slipKinds.tsx`'s descriptor registry; this component looks up ONE
 * descriptor for the turn's kind and renders the shared state machine
 * (pending → stale/decided) around it:
 *
 *  - proposal        — a span edit; a word-level before/after diff → Accept /
 *                      Revise… / Decline. Accept applies the stored anchor and
 *                      refreshes the galley; the slip collapses to a receipt.
 *  - append_proposal — continue-from-here; the new blocks previewed as added
 *                      paragraphs → Accept appends (galley + word count).
 *  - fact / anchor   — a proposed Canon fact / voice anchor → Approve / Reject,
 *                      wired to the TABLE-scoped decision endpoints.
 *  - letter          — the editor's-letter delivery card (fully delegated to
 *                      <LetterSlip>, before this component's decision machinery).
 *
 * The slip is a SINGLE-DECISION state machine (the server rejects re-deciding a
 * settled slip). A declined proposal reopens with **Ask again** — an honest
 * revise, NOT state resurrection (this deviates from the prototype, which let
 * you re-Accept a declined slip; the note in the reopened body documents it).
 *
 * CVD discipline (the writer is red-green colourblind): every state cue carries
 * a TEXT label + a glyph + a border-STYLE (solid/dashed/dotted), never hue
 * alone — the theme's non-hue redundancy mandate. Green is retired to teal.
 */
import { useState } from 'react';

import {
  acceptTableProposal,
  declineTableProposal,
  reviseTableProposal,
  approveTableFact,
  rejectTableFact,
  approveTableAnchor,
  rejectTableAnchor,
  isStaleProposalError,
  proposalConflictState,
  gateConflictStatus,
  errText,
  type TableTurn,
  type TableTurnKind,
  type ProposalPayload,
  type AppendProposalPayload,
  type FactPayload,
  type AnchorPayload,
  type ProposalState,
} from '../api';
import type { LiveTableTurn } from './useTableStream';
import { SLIP_KIND_REGISTRY, type DecidedState, type SlipKind } from './slipKinds';

export interface ProposalSlipProps {
  turn: TableTurn | LiveTableTurn;
  projectId: string;
  /**
   * After an Accept (or accepted append) applies, refresh the galley Manuscript
   * and flash the landed block. WorkspacePage re-fetches the manuscript, flips
   * to it, applies the blocks, and scrolls+flashes `blockId` when given.
   */
  onProposalApplied?: (blockId?: string) => void;
  /** A revise submitted → drive the new pending slip's stream on this job id. */
  onReviseStarted?: (jobId: string) => void;
  /**
   * An accept kicked off a post-accept enrichment job (fact/anchor extraction).
   * The pane watches this job so the resulting slips land without an unrelated
   * interaction (review E). Only fired when the accept response carried an id.
   */
  onEnrichmentStarted?: (jobId: string) => void;
  /** Reserved (parity with ChatTurn) — a slip may cite a fragment later. */
  onGotoCite?: (doc: string, refId: string) => void;
  // ---- riff_pitch only (Phase 4) — forwarded verbatim into the pitch card's
  // delegated body; every other kind ignores them. ----
  /** A pitch Take submitted a proposal job — the pane drives its stream. */
  onPitchTaken?: (jobId: string) => void;
  /** Steer… on a pitch — open the riff group's steer input for its root. */
  onSteerPitch?: (rootSeq: number) => void;
  /** "view proposal →" — jump the thread to the generated proposal seq. */
  onGotoProposal?: (seq: number) => void;
}

/** A compact, honest "when" for a decided slip (empty when absent/unparseable). */
function fmtWhen(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function ProposalSlipComponent({
  turn,
  projectId,
  onProposalApplied,
  onReviseStarted,
  onEnrichmentStarted,
  onGotoCite,
  onPitchTaken,
  onSteerPitch,
  onGotoProposal,
}: ProposalSlipProps): React.ReactElement {
  const kind = (turn.kind ?? 'text') as TableTurnKind;
  const payload = turn.payload as Record<string, unknown> | undefined;
  const seq = turn.seq;
  // `ChatTurn` only ever dispatches a turn to <ProposalSlip> when its kind is
  // in `SLIP_KINDS` (the registry's own keys — see slipKinds.tsx), so this
  // lookup is total for every turn this component actually renders.
  const descriptor = SLIP_KIND_REGISTRY[kind as SlipKind];

  // The decided state is ALWAYS the server's — never optimistic. A decision is
  // set only after the server confirms (or a 409 tells us the authoritative
  // state), so a lost CAS race can never leave the slip claiming an outcome the
  // server didn't record.
  const [decision, setDecision] = useState<DecidedState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Seed `stale` from the persisted payload: a slip the server already flagged
  // stale (a lost accept CAS race, durably recorded) must rehydrate into the
  // "text has moved" state, not pending buttons.
  const [stale, setStale] = useState<boolean>(
    () => Boolean((payload as ProposalPayload | undefined)?.stale),
  );
  const [reviseOpen, setReviseOpen] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [bodyOpen, setBodyOpen] = useState(false);

  // ---- letter: the editor's-letter delivery card (Task 7) ------------------
  if (kind === 'letter') {
    return descriptor.renderBody({ turn, payload, projectId, onGotoCite });
  }

  // ---- continuity: the canon-crosscheck result (GW 3.4) --------------------
  // Read-only like `letter` — it delegates its whole card to <ContinuitySlip>
  // and never reaches the decision machinery below.
  if (kind === 'continuity') {
    return descriptor.renderBody({ turn, payload, projectId, onGotoCite });
  }

  // ---- riff_pitch: the pitch card owns its own decision machine (Phase 4) ---
  // Like `letter`, it delegates its whole card; ProposalSlip's proposal/canon
  // state machine below never runs for it.
  if (kind === 'riff_pitch') {
    return descriptor.renderBody({
      turn,
      payload,
      projectId,
      onGotoCite,
      onPitchTaken,
      onSteerPitch,
      onGotoProposal,
    });
  }

  const decided: DecidedState | null = decision ?? descriptor.terminalState(payload);
  const isProposal = kind === 'proposal' || kind === 'append_proposal';
  const label = (payload?.label as string | undefined) ?? undefined;

  // ---- decision handlers ---------------------------------------------------
  // Settle a proposal decision from the AUTHORITATIVE terminal state a 409
  // carried (someone decided the slip out from under us) — never for a `pending`
  // conflict (that isn't a decided outcome). Returns true when it settled.
  const settleFromProposalConflict = (err: unknown): boolean => {
    const st: ProposalState | null = proposalConflictState(err);
    if (st && st !== 'pending') {
      setStale(false);
      setDecision(st);
      return true;
    }
    return false;
  };

  const doAccept = () => {
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        // Await the server — accept applies synchronously — then set the decided
        // state from the AFTER-image the response carries (no optimistic 'applied').
        const { turn: updated, post_accept_job_id } = await acceptTableProposal(projectId, seq);
        const p = (updated.payload ?? {}) as ProposalPayload & AppendProposalPayload;
        const settled = (p.state as ProposalState | undefined) ?? 'applied';
        setDecision(
          settled === 'declined' || settled === 'superseded' ? settled : 'applied',
        );
        if (settled === 'applied') {
          const blockId = p.applied_span?.block_id ?? p.appended_ids?.[0];
          onProposalApplied?.(blockId);
          // The accept enqueued fact/anchor enrichment — the pane watches it so
          // the resulting slips land without an unrelated interaction.
          if (post_accept_job_id) onEnrichmentStarted?.(post_accept_job_id);
        }
      } catch (err) {
        if (isStaleProposalError(err)) setStale(true);
        else if (!settleFromProposalConflict(err)) {
          setError(errText(err, 'Could not apply the slip'));
        }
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
        await declineTableProposal(projectId, seq);
        setDecision('declined');
      } catch (err) {
        if (isStaleProposalError(err)) setStale(true);
        else if (!settleFromProposalConflict(err)) {
          setError(errText(err, 'Could not decline the slip'));
        }
      } finally {
        setBusy(false);
      }
    })();
  };

  const doRevise = () => {
    const fb = feedback.trim();
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        const { job_id } = await reviseTableProposal(projectId, seq, fb);
        setStale(false);
        setReviseOpen(false);
        setDecision('superseded');
        onReviseStarted?.(job_id);
      } catch (err) {
        if (!settleFromProposalConflict(err)) {
          setError(errText(err, 'Could not send the revision'));
        }
      } finally {
        setBusy(false);
      }
    })();
  };

  // Set a STALE slip aside durably: a stale-but-pending slip is declinable
  // server-side, so Dismiss declines it (not a local hide) and collapses to the
  // Declined receipt — the dismissal survives a reload.
  const doStaleDismiss = () => {
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        await declineTableProposal(projectId, seq);
        setStale(false);
        setDecision('declined');
      } catch (err) {
        if (isStaleProposalError(err)) return; // still stale — keep the stale card
        if (!settleFromProposalConflict(err)) {
          setError(errText(err, 'Could not set the slip aside'));
        }
      } finally {
        setBusy(false);
      }
    })();
  };

  const doCanonDecision = (approve: boolean) => {
    setBusy(true);
    setError(null);
    void (async () => {
      try {
        if (kind === 'fact') {
          const factId = (payload as FactPayload | undefined)?.fact_id ?? '';
          if (approve) await approveTableFact(projectId, factId);
          else await rejectTableFact(projectId, factId);
        } else {
          const anchorId = (payload as AnchorPayload | undefined)?.anchor_id ?? '';
          if (approve) await approveTableAnchor(projectId, anchorId);
          else await rejectTableAnchor(projectId, anchorId);
        }
        setDecision(approve ? 'approved' : 'rejected');
      } catch (err) {
        // A gate 409 carries the AUTHORITATIVE status — settle the slip from it
        // (approved/rejected) rather than erroring on a lost race.
        const status = gateConflictStatus(err);
        if (status === 'approved' || status === 'rejected') setDecision(status);
        else setError(errText(err, approve ? 'Could not approve the slip' : 'Could not reject the slip'));
      } finally {
        setBusy(false);
      }
    })();
  };

  // ---- the slip body (shared by pending + read-only reopen) ----------------
  const renderBody = (): React.ReactElement =>
    descriptor.renderBody({ turn, payload, projectId, onGotoCite });

  const errorNote = error && (
    <p className="bp-slip-error" data-testid="bp-slip-error" role="alert">
      {error}
    </p>
  );

  const reviseInput = reviseOpen && (
    <div className="bp-slip-revise" data-testid="bp-slip-revise">
      <textarea
        className="bp-slip-revise-input"
        data-testid="bp-slip-revise-input"
        placeholder="What should change? (e.g. cooler, keep my bones)"
        value={feedback}
        onChange={(e) => setFeedback(e.target.value)}
        rows={2}
        disabled={busy}
      />
      <div className="bp-slip-actions">
        <button
          type="button"
          className="bp-slip-btn bp-slip-btn--primary"
          data-testid="bp-slip-revise-send"
          onClick={doRevise}
          disabled={busy || feedback.trim().length === 0}
        >
          Send it back
        </button>
        <button
          type="button"
          className="bp-slip-btn"
          onClick={() => {
            setReviseOpen(false);
            setFeedback('');
          }}
          disabled={busy}
        >
          Cancel
        </button>
      </div>
    </div>
  );

  // ---- decided → a receipt line that reopens ------------------------------
  if (decided) {
    const { glyph, lead } = descriptor.receiptCopy(decided, label);
    const when = fmtWhen((payload as ProposalPayload | undefined)?.decided_at);
    // Ask-again is offered ONLY on a declined proposal — an honest revise, not
    // a re-Accept (the server won't re-decide a settled slip).
    const canAskAgain = isProposal && decided === 'declined';
    return (
      <div
        className={`bp-slip-receipt bp-slip-receipt--${decided}`}
        data-testid="bp-slip-receipt"
        data-state={decided}
      >
        <div className="bp-slip-receipt-line">
          <span className="bp-slip-receipt-glyph" aria-hidden="true">{glyph}</span>
          <span className="bp-slip-receipt-text">{lead}</span>
          <span className="bp-slip-receipt-meta">You{when ? ` · ${when}` : ''}</span>
          <button
            type="button"
            className="bp-slip-reopen"
            data-testid="bp-slip-reopen"
            aria-expanded={bodyOpen}
            onClick={() => setBodyOpen((v) => !v)}
          >
            {bodyOpen ? 'hide slip ▴' : 'view slip ▾'}
          </button>
        </div>
        {bodyOpen && (
          <div className="bp-slip bp-slip--reopened" data-testid="bp-slip" data-kind={kind} data-state={decided}>
            {renderBody()}
            {canAskAgain && (
              <>
                <p className="bp-slip-note">
                  This slip is a single decision — a declined slip can't be re-accepted. Ask again
                  to have the Writer take a fresh pass.
                </p>
                {reviseInput}
                {!reviseOpen && (
                  <div className="bp-slip-actions">
                    <button
                      type="button"
                      className="bp-slip-btn bp-slip-btn--primary"
                      onClick={() => setReviseOpen(true)}
                    >
                      Ask again
                    </button>
                  </div>
                )}
                {errorNote}
              </>
            )}
          </div>
        )}
      </div>
    );
  }

  // ---- stale (accept 409, or a payload-flagged lost race) → "text has moved"
  if (stale) {
    return (
      <div className="bp-slip bp-slip--stale" data-testid="bp-slip-stale" data-kind={kind} data-state="stale">
        <div className="bp-slip-head bp-slip-head--warn">
          <span className="bp-slip-tag">The text has moved</span>
          <span className="bp-slip-sub">since this slip</span>
        </div>
        <p className="bp-slip-stale-note">
          The manuscript changed under this slip, so it couldn't be applied cleanly. Have the
          Writer re-draft against the current text, or set it aside.
        </p>
        {reviseInput}
        {!reviseOpen && (
          <div className="bp-slip-actions">
            <button
              type="button"
              className="bp-slip-btn bp-slip-btn--primary"
              onClick={() => setReviseOpen(true)}
              disabled={busy}
            >
              Re-draft
            </button>
            {/* Dismiss DECLINES the stale-but-pending slip server-side (durable),
                collapsing to the Declined receipt — not a local hide. */}
            <button
              type="button"
              className="bp-slip-btn"
              onClick={doStaleDismiss}
              disabled={busy}
            >
              Dismiss
            </button>
          </div>
        )}
        {errorNote}
      </div>
    );
  }

  // ---- pending → the card with live actions -------------------------------
  const tag = descriptor.tag;
  return (
    <div className="bp-slip" data-testid="bp-slip" data-kind={kind} data-state="pending">
      <div className={`bp-slip-head${kind === 'fact' || kind === 'anchor' ? ' bp-slip-head--red' : ''}`}>
        <span className="bp-slip-tag">{tag}</span>
        {label && <span className="bp-slip-sub">{label}</span>}
      </div>
      {renderBody()}
      {reviseInput}
      {!reviseOpen &&
        descriptor.actions({
          busy,
          onAccept: doAccept,
          onDecline: doDecline,
          onReviseOpen: () => setReviseOpen(true),
          onApprove: () => doCanonDecision(true),
          onReject: () => doCanonDecision(false),
        })}
      {errorNote}
    </div>
  );
}

export const ProposalSlip = ProposalSlipComponent;
