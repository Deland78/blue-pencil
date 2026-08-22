/**
 * ChatTurn (GW3 Phase 2, "The Desk", Task 7).
 *
 * One line of the desk transcript — a SCRIPT TRANSCRIPT unit, not a chat bubble.
 * An ink-rule runs down the left in the speaker's colour; a small-caps speaker
 * slug names who is talking (in that speaker's ink); the prose is serif. Ported
 * from the prototype's `.msg` rules.
 *
 * Phase 2 the Editor and Writer actually speak, and their replies STREAM in. The
 * component accepts either a persisted `TableTurn` or a live `LiveTableTurn`:
 *  - A STREAMING row (streaming && !done) shows a handwriting caret at the text
 *    tail and a "writing…" marker in the slug — the "in progress" cue reads from
 *    shape + motion + a word label, never from hue (the writer is colourblind).
 *  - CITATION CHIPS (`turn.citations`) are interactive this phase: a chip is a
 *    real button that calls `onGotoCite(doc, ref_id)` to jump + flash the galley.
 *  - The author's brought fragments (`turn.quotes`) stay PASSIVE cite references
 *    — they came FROM the writer, so there is nothing to jump to.
 *
 * Colour discipline (red-green colourblind): author = bone/black ink identity,
 * Editor = vermillion `--bp-red`, Writer = blue. Every slug's text carries the
 * meaning; colour only reinforces it.
 */
import { memo, useState } from 'react';
import type { TableTurn, TableSpeaker, TableTurnKind, TableQuoteWire, TableCitation } from '../api';
import type { LiveTableTurn } from './useTableStream';
import { docLabel, snippet } from './quotes';
import { ProposalSlip } from './ProposalSlip';
import { PitchSlip } from './PitchSlip';
import { DismissAffordance } from './DismissAffordance';
import { SLIP_KINDS, SLIP_KIND_REGISTRY, type SlipKind } from './slipKinds';

/** Small-caps speaker name, in the speaker's own ink. */
const SPEAKER_NAME: Record<TableSpeaker, string> = {
  author: 'YOU',
  editor: 'THE EDITOR',
  writer: 'THE WRITER',
  system: 'THE TABLE',
};

/** The pencil each speaker holds — the reinforcing text label beside the slug. */
const SPEAKER_ROLE: Record<TableSpeaker, string> = {
  author: 'black ink',
  editor: 'red pencil',
  writer: 'blue pencil',
  system: '',
};

/**
 * CSS class suffix per speaker. The author's line wears the prototype's `.you`
 * identity ink (bone/black), so `author` maps to `you`; the rest map straight.
 */
const SPEAKER_CLASS: Record<TableSpeaker, string> = {
  author: 'you',
  editor: 'editor',
  writer: 'writer',
  system: 'system',
};

/**
 * A live (streamed) row is the ONLY shape carrying a `done` flag — a persisted
 * `TableTurn` has none. That flag is how we tell the two apart; its text may
 * still carry raw citation markers (persisted text is already clean).
 */
function isLiveRow(turn: TableTurn | LiveTableTurn): turn is LiveTableTurn {
  return 'done' in turn;
}

/** In-flight is DERIVED — a live row that hasn't finalized (`!done`). */
function isStreaming(turn: TableTurn | LiveTableTurn): boolean {
  return isLiveRow(turn) && turn.done !== true;
}

const CITE_OPENER = '[cite:';

/**
 * Display-only sanitiser for the STREAMED text of a live row. The model emits
 * `[cite:doc:ref]` markers inline; the validated citation CHIPS arrive only at
 * reconcile (from the persisted turn), so a raw marker must never type itself
 * out mid-stream — not even a single character of one split across deltas.
 *
 * We strip every COMPLETE `[cite:…]` marker, then hold back a trailing PARTIAL
 * marker: text ending in a prefix of the `[cite:` opener (`[`, `[c`, …) or an
 * unclosed `[cite:…` tail. A real, non-citation bracket (e.g. `[see below]`, or
 * a lone `[x`) is left untouched. The reconciled/persisted text is already
 * clean, so this is a no-op there.
 */
function stripStreamingCitations(text: string): string {
  let out = text.replace(/\[cite:[^\]]*\]/g, '');
  const lastOpen = out.lastIndexOf('[');
  if (lastOpen !== -1) {
    const tail = out.slice(lastOpen);
    if (!tail.includes(']') && (CITE_OPENER.startsWith(tail) || tail.startsWith(CITE_OPENER))) {
      out = out.slice(0, lastOpen);
    }
  }
  return out;
}

export interface ChatTurnProps {
  turn: TableTurn | LiveTableTurn;
  /** Jump + flash the galley to a cited fragment (Phase 2). Absent = chips render passive-safe. */
  onGotoCite?: (doc: string, refId: string) => void;
  /** Phase 3 slips: this project's id (a slip's decision endpoints are project-scoped). */
  projectId?: string;
  /** Phase 3: after an Accept applies, refresh the galley + flash the landed block. */
  onProposalApplied?: (blockId?: string) => void;
  /** Phase 3: a revise submitted → drive the new pending slip's stream. */
  onReviseStarted?: (jobId: string) => void;
  /** Phase 3 (review E): an accept kicked off enrichment — the pane watches the job. */
  onEnrichmentStarted?: (jobId: string) => void;
  /** Phase 4: a pitch Take submitted a proposal job — the pane drives its stream. */
  onPitchTaken?: (jobId: string) => void;
  /** Phase 4: Steer… on a pitch — open the riff group's steer input for its root. */
  onSteerPitch?: (rootSeq: number) => void;
  /** Phase 4: "view proposal →" — jump the thread to the generated proposal seq. */
  onGotoProposal?: (seq: number) => void;
  /** Phase 4 (B2): a Take whose draft job failed to START (null job_id) — the
   *  pane arms its stalled-retry banner on the returned turn seq. */
  onPitchStalled?: (turnSeq: number) => void;
}

function ChatTurnComponent({
  turn,
  onGotoCite,
  projectId,
  onProposalApplied,
  onReviseStarted,
  onEnrichmentStarted,
  onPitchTaken,
  onSteerPitch,
  onGotoProposal,
  onPitchStalled,
}: ChatTurnProps): React.ReactElement {
  const role = SPEAKER_ROLE[turn.speaker];
  const streaming = isStreaming(turn);
  const kind = (turn.kind ?? 'text') as TableTurnKind;
  // Phase 5 (DM1): an editor/writer chat leg is dismissable — informational
  // feedback that this turn wasn't useful. `dismissed` is RENDER-DERIVED (Fix
  // G) — it ORs the persisted payload state with a local optimistic flag, so a
  // turn dismissed elsewhere (another tab / a stream reconcile / a refetch)
  // stops showing a live Dismiss control on the very next render, not only
  // after a full remount (this component is memo'd). (Hooks run
  // unconditionally, before the slip early-return below.)
  const payloadDismissed =
    (turn.payload as { state?: string } | undefined)?.state === 'dismissed';
  const [locallyDismissed, setLocallyDismissed] = useState(false);
  const dismissed = payloadDismissed || locallyDismissed;
  // A riff leg is INFORMATIONAL prose (not a slip) that renders indented inside
  // its group with a non-hue leg marker in the slug. Its streaming marker reads
  // "riffing…" instead of "writing…" so the exchange announces itself honestly.
  const isRiffLeg = kind === 'riff';
  const riffPayload = isRiffLeg
    ? (turn.payload as { segment?: number; leg?: number } | undefined)
    : undefined;
  const legLabel =
    riffPayload && typeof riffPayload.leg === 'number'
      ? `leg ${riffPayload.leg}${
          typeof riffPayload.segment === 'number' && riffPayload.segment > 1
            ? ` · pass ${riffPayload.segment}`
            : ''
        }`
      : null;

  // ---- Phase 3: paper slips ------------------------------------------------
  // A non-text/divider leg is a slip. While it STREAMS it shows an honest
  // "drafting…" state (a slip never types out token-by-token — it renders whole
  // on completion); once finalized it renders <ProposalSlip> from its payload.
  if (SLIP_KINDS.has(kind)) {
    // The honest "drafting…" label comes from the SINGLE source of truth — the
    // slip-kind registry — so ChatTurn can never drift from it (the old shadow
    // DRAFTING_LABEL map is deleted; fact/anchor carry none → generic fallback).
    const draftingLabel = SLIP_KIND_REGISTRY[kind as SlipKind]?.draftingLabel ?? 'drafting…';
    if (streaming) {
      return (
        <div
          className={`bp-msg bp-msg-${SPEAKER_CLASS[turn.speaker]}`}
          data-testid="bp-msg"
          data-seq={turn.seq}
          data-streaming="true"
          data-kind={kind}
        >
          <div className="bp-msg-slug">
            <span className="bp-msg-name">{SPEAKER_NAME[turn.speaker]}</span>
            {role && <span className="bp-msg-role"> · {role}</span>}
          </div>
          <div className="bp-slip-drafting" data-testid="bp-slip-drafting" aria-live="polite">
            <span className="bp-slip-drafting-dot" />
            <span className="bp-slip-drafting-dot" />
            <span className="bp-slip-drafting-dot" />
            <span className="bp-slip-drafting-label">{draftingLabel}</span>
          </div>
        </div>
      );
    }
    // project_id lives only on a persisted TableTurn; a live row relies on the
    // threaded `projectId` prop (TablePane always passes it).
    const slipProjectId =
      projectId ?? ('project_id' in turn ? turn.project_id : '') ?? '';
    // A finalized slip renders inside a data-seq wrapper so "view proposal →"
    // (and any thread jump) can find and flash it (J4) — the prose + streaming
    // paths already carry data-seq; without this a settled slip was unjumpable.
    // riff_pitch owns its OWN decideable card (Take / Steer… / Decline), a peer
    // of ProposalSlip rather than one of its kinds — ChatTurn dispatches it
    // straight to <PitchSlip> so its verb callbacks + the stalled-take signal
    // reach it directly (ProposalSlip forwards a fixed set that can't carry them).
    if (kind === 'riff_pitch') {
      return (
        <div className="bp-slip-anchor" data-seq={turn.seq} data-kind={kind}>
          <PitchSlip
            turn={turn}
            projectId={slipProjectId}
            onPitchTaken={onPitchTaken}
            onPitchStalled={onPitchStalled}
            onSteerPitch={onSteerPitch}
            onGotoProposal={onGotoProposal}
          />
        </div>
      );
    }
    return (
      <div className="bp-slip-anchor" data-seq={turn.seq} data-kind={kind}>
        <ProposalSlip
          turn={turn}
          projectId={slipProjectId}
          onProposalApplied={onProposalApplied}
          onReviseStarted={onReviseStarted}
          onEnrichmentStarted={onEnrichmentStarted}
          onGotoCite={onGotoCite}
        />
      </div>
    );
  }
  // Live rows carry raw streamed text (possibly mid-marker); persisted rows are
  // already clean. Strip citation markers from the streamed display only.
  const bodyText = isLiveRow(turn) ? stripStreamingCitations(turn.text) : turn.text;

  // Defensive: a stored turn may carry a malformed quote (missing doc, null
  // text, or a null entry) from an older schema or a bad write. Skip those
  // chips silently rather than throwing and blanking the whole transcript.
  const validQuotes = (turn.quotes ?? []).filter(
    (q): q is TableQuoteWire =>
      !!q && typeof q.doc === 'string' && typeof q.text === 'string',
  );
  const hasQuotes = validQuotes.length > 0;

  // Citation chips (AI turns) — same defensive filter as quotes, keyed on doc +
  // ref_id. Interactive: each is a real button jumping the galley.
  const validCitations = (turn.citations ?? []).filter(
    (c): c is TableCitation =>
      !!c && typeof c.doc === 'string' && typeof c.ref_id === 'string' && c.ref_id.length > 0,
  );
  const hasCitations = validCitations.length > 0;

  // Only an editor/writer prose leg is dismissable (author/system/riff are not,
  // mirroring the backend claim filter). A streaming (not-yet-persisted) row has
  // no dismissable state yet.
  const canDismiss =
    (turn.speaker === 'editor' || turn.speaker === 'writer') && kind === 'text' && !streaming;
  const turnProjectId = projectId ?? ('project_id' in turn ? turn.project_id : undefined);

  return (
    <div
      className={`bp-msg bp-msg-${SPEAKER_CLASS[turn.speaker]}${isRiffLeg ? ' bp-msg--riff-leg' : ''}${dismissed ? ' bp-msg--dismissed' : ''}`}
      data-testid="bp-msg"
      data-seq={turn.seq}
      data-kind={isRiffLeg ? 'riff' : undefined}
      data-streaming={streaming ? 'true' : undefined}
      data-dismissed={dismissed ? 'true' : undefined}
    >
      <div className="bp-msg-slug">
        <span className="bp-msg-name">{SPEAKER_NAME[turn.speaker]}</span>
        {role && <span className="bp-msg-role"> · {role}</span>}
        {legLabel && (
          // A non-hue leg marker — shape + a text label carry "which leg", never
          // colour (the writer is red-green colourblind).
          <span className="bp-riff-leg-mark" data-testid="bp-riff-leg-mark">
            <span aria-hidden="true">◆</span> {legLabel}
          </span>
        )}
        {streaming && (
          // A word label (not hue) that the row is mid-reply — CVD-safe.
          <span className="bp-msg-writing" data-testid="bp-msg-writing" aria-live="polite">
            {isRiffLeg ? 'riffing…' : 'writing…'}
          </span>
        )}
      </div>
      <div className="bp-msg-body">
        {bodyText}
        {streaming && (
          // The handwriting nib arriving at the text tail. Shape + blink carry
          // "in progress"; it uses currentColor, so it never adds a hue signal.
          <span className="bp-caret" data-testid="bp-caret" aria-hidden="true" />
        )}
      </div>

      {hasCitations && (
        <div
          className="bp-msg-citations"
          data-testid="bp-msg-citations"
          role="group"
          aria-label="Cited fragments"
        >
          {validCitations.map((cite, index) => (
            <button
              key={`${cite.doc}:${cite.ref_id}:${index}`}
              type="button"
              className="bp-cite-chip"
              data-doc={cite.doc}
              aria-label={`Jump to ${docLabel(cite.doc)}`}
              title={`Jump to ${docLabel(cite.doc)}`}
              onClick={() => onGotoCite?.(cite.doc, cite.ref_id)}
            >
              {docLabel(cite.doc)}
            </button>
          ))}
        </div>
      )}

      {hasQuotes && (
        <div className="bp-msg-cites" data-testid="bp-msg-cites" role="list">
          {validQuotes.map((quote, index) => (
            // Passive reference — the author brought these, so nothing to jump to.
            <span
              key={`${quote.doc}:${quote.block_id ?? ''}:${index}`}
              className="bp-cite"
              role="listitem"
            >
              {`${docLabel(quote.doc)} · “${snippet(quote.text, 32)}”`}
            </span>
          ))}
        </div>
      )}

      {(dismissed || (canDismiss && turnProjectId)) && (
        <div className="bp-msg-foot">
          <DismissAffordance
            projectId={turnProjectId}
            seq={turn.seq}
            dismissed={dismissed}
            onDismissed={() => setLocallyDismissed(true)}
          />
        </div>
      )}
    </div>
  );
}

/**
 * Memoized leaf: the transcript renders one <ChatTurn> per turn, and a streaming
 * delta only mutates the LIVE row's `turn` prop. Memo keeps every sibling
 * (persisted) row from re-rendering under a delta flush, so a keystroke of the
 * reply repaints just the one live line, not the whole thread.
 */
export const ChatTurn = memo(ChatTurnComponent);
