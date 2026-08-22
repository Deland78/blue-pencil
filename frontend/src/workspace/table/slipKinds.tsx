/* eslint-disable react-refresh/only-export-components -- a data registry
   module (descriptors + types), not a component file; several descriptor
   fields happen to return JSX. */
/**
 * slipKinds (GW3 Phase 4, Task 4 — R4 deferred refactor).
 *
 * A per-kind descriptor registry for the paper slips `ProposalSlip` renders.
 * Every field below is lifted VERBATIM from `ProposalSlip.tsx`'s prior
 * hand-maintained `SLIP_TAG` map, `terminalState`/`receiptCopy` functions,
 * `renderBody` switch, and the two action-button JSX blocks — this is a
 * behavior-preserving extraction, not a redesign. `ProposalSlip` becomes a
 * thin shell that looks up ONE descriptor per turn and renders from it;
 * `ChatTurn`'s `SLIP_KINDS` set (which kinds dispatch to a slip at all) now
 * derives from this registry's keys instead of being hand-maintained
 * separately, so the two can never drift.
 *
 * `letter` is a slip kind too, but its card is fully owned by `<LetterSlip>`
 * (Task 7) — its `renderBody` delegates to that component exactly as the old
 * early-return did; its other four fields are inert (never read, since
 * `ProposalSlip` returns the letter card before touching them) but present so
 * every registered kind has a uniform shape.
 */
import type { ReactElement } from 'react';

import type {
  TableTurn,
  TableTurnKind,
  ProposalPayload,
  AppendProposalPayload,
} from '../api';
import type { LiveTableTurn } from './useTableStream';
import { diffWords } from './diffWords';
import { LetterSlip } from './LetterSlip';
import { PitchSlip } from './PitchSlip';
import { ContinuitySlip } from './ContinuitySlip';

/** A settled slip outcome — the union across proposal and fact/anchor legs. */
export type DecidedState = 'applied' | 'declined' | 'superseded' | 'approved' | 'rejected';

/** The turn kinds that dispatch to a paper slip (vs. plain prose). `letter`,
 *  `riff_pitch`, and `continuity` own their whole card (delegated `renderBody`,
 *  inert other fields) — the registry still carries them so every slip kind has
 *  one shape. */
export type SlipKind =
  | 'proposal'
  | 'append_proposal'
  | 'fact'
  | 'anchor'
  | 'letter'
  | 'riff_pitch'
  | 'continuity';

/** Everything a kind's `renderBody`/`actions` need, gathered once by the shell. */
export interface SlipBodyCtx {
  turn: TableTurn | LiveTableTurn;
  payload: Record<string, unknown> | undefined;
  /** Only `letter` needs these two — every other kind's body ignores them. */
  projectId: string;
  onGotoCite?: (doc: string, refId: string) => void;
  // ---- riff_pitch only (GW3 Phase 4) — the pitch card is a full decideable
  // surface, so its delegated body threads its own callbacks (a minimal, additive
  // extension; every other kind ignores them). ----
  /** A Take submitted a proposal job — the parent drives its stream. */
  onPitchTaken?: (jobId: string) => void;
  /** Steer… — open the riff GROUP's one-line steer input for this root. */
  onSteerPitch?: (rootSeq: number) => void;
  /** "view proposal →" — jump the thread to the generated proposal turn's seq. */
  onGotoProposal?: (seq: number) => void;
}

/** The live handlers a pending slip's action buttons wire up to. */
export interface SlipActionCtx {
  busy: boolean;
  onAccept: () => void;
  onDecline: () => void;
  onReviseOpen: () => void;
  onApprove: () => void;
  onReject: () => void;
}

export interface SlipKindDescriptor {
  /** The tag shown in a pending slip's head. */
  tag: string;
  /** The "drafting…" label a STREAMING leg of this kind shows (undefined = the
   *  generic "drafting…" fallback — fact/anchor never stream, so they carry none). */
  draftingLabel: string | undefined;
  /**
   * True when the kind owns its WHOLE card (`letter` via `<LetterSlip>`,
   * `riff_pitch` via `<PitchSlip>`): its `renderBody` is the entire surface and
   * ProposalSlip never reaches the decision machinery below. The three decision
   * fields are then INERT — present only so every descriptor has a uniform shape,
   * and honest (they no longer borrow another kind's copy — see `delegatedNoop`).
   */
  delegated: boolean;
  /** Whether a persisted payload is already a TERMINAL (decided) state. */
  terminalState: (payload: Record<string, unknown> | undefined) => DecidedState | null;
  /** The receipt's lead copy + glyph for a decided state (text carries the meaning). */
  receiptCopy: (state: DecidedState, label?: string) => { glyph: string; lead: string };
  /** The slip body — shared by the pending card and a reopened receipt. */
  renderBody: (ctx: SlipBodyCtx) => ReactElement;
  /** The pending card's action buttons (null renders none — `letter` is read-only). */
  actions: (ctx: SlipActionCtx) => ReactElement | null;
}

/**
 * The inert receipt copy a DELEGATED kind carries. `letter`/`riff_pitch` render
 * their own receipts inside their own cards, so ProposalSlip never invokes this —
 * it exists only to keep the descriptor shape uniform. It returns an honestly
 * EMPTY value (not another kind's copy): earlier the `riff_pitch` descriptor lied
 * by returning PROPOSAL glyph/lead here, which the registry now refuses to do.
 */
function delegatedReceiptCopy(): { glyph: string; lead: string } {
  return { glyph: '', lead: '' };
}

// ---- shared logic, referenced by more than one descriptor (verbatim from the
// prior `terminalState`/`receiptCopy` functions, just parameterized by kind) --

function proposalFamilyTerminalState(
  payload: Record<string, unknown> | undefined,
): DecidedState | null {
  const s = payload?.state;
  return s === 'applied' || s === 'declined' || s === 'superseded' ? (s as DecidedState) : null;
}

function canonFamilyTerminalState(
  payload: Record<string, unknown> | undefined,
): DecidedState | null {
  const s = payload?.state;
  return s === 'approved' || s === 'rejected' ? (s as DecidedState) : null;
}

/** The receipt's lead copy + glyph per decided state (text carries the meaning). */
function receiptCopyFor(
  state: DecidedState,
  kind: TableTurnKind,
  label?: string,
): { glyph: string; lead: string } {
  switch (state) {
    case 'applied':
      return { glyph: '✓', lead: label ? `Applied · ${label}` : 'Applied to the manuscript' };
    case 'declined':
      return { glyph: '✕', lead: 'Declined — kept as written' };
    case 'superseded':
      return { glyph: '↻', lead: 'Revised — a new draft is on the way' };
    case 'approved':
      return kind === 'anchor'
        ? { glyph: '✓', lead: 'Added to your voice anchors' }
        : { glyph: '✓', lead: 'Added to the Canon Book' };
    case 'rejected':
      return { glyph: '✕', lead: kind === 'anchor' ? 'Rejected — not an anchor' : 'Rejected — left out of canon' };
  }
}

/** Accept / Revise… / Decline — the span + append proposal pending actions. */
function proposalActions({ busy, onAccept, onDecline, onReviseOpen }: SlipActionCtx): ReactElement {
  return (
    <div className="bp-slip-actions">
      <button
        type="button"
        className="bp-slip-btn bp-slip-btn--primary"
        onClick={onAccept}
        disabled={busy}
      >
        Accept
      </button>
      <button type="button" className="bp-slip-btn" onClick={onReviseOpen} disabled={busy}>
        Revise…
      </button>
      <button type="button" className="bp-slip-btn" onClick={onDecline} disabled={busy}>
        Decline
      </button>
    </div>
  );
}

/** Approve / Reject — the fact + anchor (canon gate) pending actions. */
function canonActions({ busy, onApprove, onReject }: SlipActionCtx): ReactElement {
  return (
    <div className="bp-slip-actions">
      <button
        type="button"
        className="bp-slip-btn bp-slip-btn--primary"
        onClick={onApprove}
        disabled={busy}
      >
        Approve
      </button>
      <button type="button" className="bp-slip-btn" onClick={onReject} disabled={busy}>
        Reject
      </button>
    </div>
  );
}

// ---- the registry ----------------------------------------------------------

export const SLIP_KIND_REGISTRY: Record<SlipKind, SlipKindDescriptor> = {
  proposal: {
    tag: 'Writer proposes',
    draftingLabel: 'drafting a fix…',
    delegated: false,
    terminalState: proposalFamilyTerminalState,
    receiptCopy: (state, label) => receiptCopyFor(state, 'proposal', label),
    renderBody: ({ payload }) => {
      const p = (payload ?? {}) as ProposalPayload;
      const d = diffWords(p.matched_text ?? '', p.new_text ?? '');
      // The colour + strikethrough are visual-only; a screen reader gets the
      // change direction from a visually-hidden "deleted:"/"added:" prefix so
      // the diff is perceivable non-visually (review L).
      return (
        <div className="bp-slip-diff" data-testid="bp-slip-diff">
          {d.pre}
          {d.del && (
            <del>
              <span className="bp-visually-hidden">deleted: </span>
              {d.del}
            </del>
          )}
          {d.add && (
            <ins>
              <span className="bp-visually-hidden">added: </span>
              {d.add}
            </ins>
          )}
          {d.suf}
        </div>
      );
    },
    actions: proposalActions,
  },
  append_proposal: {
    tag: 'Writer proposes',
    draftingLabel: 'continuing…',
    delegated: false,
    terminalState: proposalFamilyTerminalState,
    receiptCopy: (state, label) => receiptCopyFor(state, 'append_proposal', label),
    renderBody: ({ payload }) => {
      const p = (payload ?? {}) as AppendProposalPayload;
      return (
        <div className="bp-slip-diff bp-slip-append" data-testid="bp-slip-append">
          {(p.new_blocks ?? []).map((block, i) => (
            <p key={i}>
              <ins>
                <span className="bp-visually-hidden">added: </span>
                {block}
              </ins>
            </p>
          ))}
        </div>
      );
    },
    actions: proposalActions,
  },
  fact: {
    tag: 'Proposed canon',
    draftingLabel: undefined,
    delegated: false,
    terminalState: canonFamilyTerminalState,
    receiptCopy: (state, label) => receiptCopyFor(state, 'fact', label),
    // fact / anchor — the proposed prose rides on the turn's text.
    renderBody: ({ turn }) => <div className="bp-slip-diff bp-slip-canon">{turn.text}</div>,
    actions: canonActions,
  },
  anchor: {
    tag: 'Proposed voice anchor',
    draftingLabel: undefined,
    delegated: false,
    terminalState: canonFamilyTerminalState,
    receiptCopy: (state, label) => receiptCopyFor(state, 'anchor', label),
    renderBody: ({ turn }) => <div className="bp-slip-diff bp-slip-canon">{turn.text}</div>,
    actions: canonActions,
  },
  letter: {
    tag: 'Editorial letter',
    draftingLabel: 'writing the letter…',
    // The letter card owns its own state machine (loading/error/read-only) —
    // it never reaches ProposalSlip's decided/stale/pending branches. Its three
    // decision fields are INERT (delegated); they carry no borrowed copy.
    delegated: true,
    terminalState: () => null,
    receiptCopy: delegatedReceiptCopy,
    renderBody: ({ turn, projectId, onGotoCite }) => (
      <LetterSlip turn={turn} projectId={projectId} onGotoCite={onGotoCite} />
    ),
    actions: () => null,
  },
  riff_pitch: {
    tag: 'Pitch',
    // The pitches leg streams start/end per persisted pitch — an honest label
    // while the row is mid-arrival (it renders whole on completion, not token
    // by token).
    draftingLabel: 'sketching a pitch…',
    // The pitch card owns its own single-decision state machine (pending →
    // taken/declined/superseded) inside <PitchSlip>, which ChatTurn dispatches to
    // directly. Its three decision fields are INERT (delegated) — earlier the
    // receiptCopy LIED by returning PROPOSAL copy; it now carries none.
    delegated: true,
    terminalState: () => null,
    receiptCopy: delegatedReceiptCopy,
    renderBody: ({ turn, projectId, onPitchTaken, onSteerPitch, onGotoProposal }) => (
      <PitchSlip
        turn={turn}
        projectId={projectId}
        onPitchTaken={onPitchTaken}
        onSteerPitch={onSteerPitch}
        onGotoProposal={onGotoProposal}
      />
    ),
    actions: () => null,
  },
  continuity: {
    tag: 'Continuity',
    // A crosscheck slip is POSTED WHOLE (the gate runs as a background job, then
    // the one result turn lands) — it never streams a token at a time, so it
    // carries no drafting label.
    draftingLabel: undefined,
    // The continuity card is read-only and owns its whole surface via
    // <ContinuitySlip> (the LetterSlip precedent). Its three decision fields are
    // INERT — present only to keep the descriptor shape uniform, and honest (no
    // borrowed receipt copy).
    delegated: true,
    terminalState: () => null,
    receiptCopy: delegatedReceiptCopy,
    renderBody: ({ turn, projectId, onGotoCite }) => (
      <ContinuitySlip turn={turn} projectId={projectId} onGotoCite={onGotoCite} />
    ),
    actions: () => null,
  },
};

/** The turn kinds that dispatch to a paper slip (`ChatTurn`'s prose/slip split). */
export const SLIP_KINDS: ReadonlySet<TableTurnKind> = new Set(
  Object.keys(SLIP_KIND_REGISTRY) as TableTurnKind[],
);
