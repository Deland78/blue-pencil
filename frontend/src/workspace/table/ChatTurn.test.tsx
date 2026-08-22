import { describe, it, expect, vi } from 'vitest';
import { render, screen, within, fireEvent } from '@testing-library/react';

import { ChatTurn } from './ChatTurn';
import type { TableTurn } from '../api';
import type { LiveTableTurn } from './useTableStream';

function turn(overrides: Partial<TableTurn> = {}): TableTurn {
  return {
    id: 't1',
    project_id: 'p1',
    seq: 1,
    speaker: 'author',
    kind: 'text',
    text: 'Does the ending land, or am I explaining it to death?',
    quotes: [],
    addressed: 'editor',
    created_at: '2026-07-10T12:00:00.000Z',
    ...overrides,
  };
}

describe('ChatTurn — the script-transcript line', () => {
  it('renders an author turn as YOU · black ink with serif prose (not a bubble)', () => {
    render(<ChatTurn turn={turn()} />);
    const msg = screen.getByTestId('bp-msg');
    // Speaker slug in the author's identity ink.
    expect(msg).toHaveClass('bp-msg-you');
    expect(within(msg).getByText('YOU')).toBeInTheDocument();
    expect(within(msg).getByText(/black ink/i)).toBeInTheDocument();
    // Serif prose body carries the message text.
    expect(within(msg).getByText(/Does the ending land/)).toBeInTheDocument();
  });

  it('renders an editor turn as THE EDITOR · red pencil', () => {
    render(<ChatTurn turn={turn({ speaker: 'editor', text: 'It lands.' })} />);
    const msg = screen.getByTestId('bp-msg');
    expect(msg).toHaveClass('bp-msg-editor');
    expect(within(msg).getByText('THE EDITOR')).toBeInTheDocument();
    expect(within(msg).getByText(/red pencil/i)).toBeInTheDocument();
  });

  it('renders a writer turn as THE WRITER · blue pencil', () => {
    render(<ChatTurn turn={turn({ speaker: 'writer', text: 'On it.' })} />);
    const msg = screen.getByTestId('bp-msg');
    expect(msg).toHaveClass('bp-msg-writer');
    expect(within(msg).getByText('THE WRITER')).toBeInTheDocument();
    expect(within(msg).getByText(/blue pencil/i)).toBeInTheDocument();
  });

  it('shows an author turn\'s quotes as PASSIVE cite references (no dead controls)', () => {
    const withQuotes = turn({
      quotes: [
        { doc: 'manuscript', block_id: 'b7', text: 'the kill switch under the desk' },
        { doc: 'letter', block_id: null, text: 'this scene drags' },
      ],
    });
    render(<ChatTurn turn={withQuotes} />);
    const msg = screen.getByTestId('bp-msg');
    const cites = within(msg).getByTestId('bp-msg-cites');
    // Rendered, labelled — but not buttons (gotoCite is Phase 2).
    expect(within(cites).queryByRole('button')).toBeNull();
    expect(cites).toHaveTextContent('Manuscript');
    expect(cites).toHaveTextContent("Editor's Letter");
    expect(cites).toHaveTextContent(/kill switch/);
  });

  it('renders no cite row when a turn has no quotes', () => {
    render(<ChatTurn turn={turn({ quotes: [] })} />);
    expect(screen.queryByTestId('bp-msg-cites')).toBeNull();
  });

  it('skips malformed stored quotes silently (missing doc / null text / null entry) without throwing', () => {
    const malformed = turn({
      quotes: [
        { doc: 'manuscript', block_id: 'b1', text: 'the good fragment' },
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { block_id: 'b2', text: 'no doc' } as any,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { doc: 'letter', block_id: null, text: null } as any,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        null as any,
      ],
    });
    expect(() => render(<ChatTurn turn={malformed} />)).not.toThrow();
    const cites = screen.getByTestId('bp-msg-cites');
    // Only the one well-formed quote is rendered.
    expect(within(cites).getAllByRole('listitem')).toHaveLength(1);
    expect(cites).toHaveTextContent('the good fragment');
  });

  it('renders no cite row when every quote is malformed', () => {
    const allBad = turn({
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      quotes: [{ text: 'x' } as any, null as any],
    });
    expect(() => render(<ChatTurn turn={allBad} />)).not.toThrow();
    expect(screen.queryByTestId('bp-msg-cites')).toBeNull();
  });
});

function liveTurn(overrides: Partial<LiveTableTurn> = {}): LiveTableTurn {
  // In-flight is derived from `!done`; there is no per-row `streaming` field.
  return { seq: 2, speaker: 'editor', text: 'It lands', done: false, ...overrides };
}

describe('ChatTurn — Phase 2 streaming + interactive citations', () => {
  it('renders a handwriting caret (and a "writing" marker) for a streaming live turn', () => {
    render(<ChatTurn turn={liveTurn()} />);
    const msg = screen.getByTestId('bp-msg');
    expect(msg).toHaveAttribute('data-streaming', 'true');
    expect(within(msg).getByTestId('bp-caret')).toBeInTheDocument();
    // A non-hue, word-label cue that the row is in progress.
    expect(within(msg).getByTestId('bp-msg-writing')).toHaveTextContent(/writing/i);
  });

  it('renders NO caret for a finalized (done) live turn', () => {
    render(<ChatTurn turn={liveTurn({ done: true })} />);
    expect(screen.queryByTestId('bp-caret')).toBeNull();
    expect(screen.queryByTestId('bp-msg-writing')).toBeNull();
  });

  it('renders NO caret for a persisted (non-live) turn', () => {
    render(<ChatTurn turn={turn({ speaker: 'editor', text: 'It lands.' })} />);
    expect(screen.queryByTestId('bp-caret')).toBeNull();
  });

  it('renders citation chips as real buttons that call onGotoCite with {doc, ref_id}', () => {
    const onGotoCite = vi.fn();
    render(
      <ChatTurn
        turn={turn({
          speaker: 'editor',
          text: 'It lands.',
          citations: [
            { doc: 'manuscript', ref_id: 'b7' },
            { doc: 'letter', ref_id: 'plan-x' },
          ],
        })}
        onGotoCite={onGotoCite}
      />,
    );
    const chips = screen.getByTestId('bp-msg-citations');
    const buttons = within(chips).getAllByRole('button');
    expect(buttons).toHaveLength(2);
    // Labelled by doc — no raw marker/bracket text leaks.
    expect(chips).toHaveTextContent('Manuscript');
    expect(chips).toHaveTextContent("Editor's Letter");
    expect(chips.textContent ?? '').not.toMatch(/[[\]{}]|ref_id|\bcite\b/i);
    // Clicking jumps the galley with the exact doc + ref id.
    fireEvent.click(buttons[0]);
    expect(onGotoCite).toHaveBeenCalledWith('manuscript', 'b7');
  });

  it('skips malformed citations silently (missing doc / blank ref_id) without throwing', () => {
    const t = turn({
      speaker: 'editor',
      text: 'x',
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      citations: [{ doc: 'canon', ref_id: 'f1' }, { ref_id: 'no-doc' } as any, { doc: 'letter', ref_id: '' } as any],
    });
    expect(() => render(<ChatTurn turn={t} />)).not.toThrow();
    const chips = screen.getByTestId('bp-msg-citations');
    expect(within(chips).getAllByRole('button')).toHaveLength(1);
  });

  it('renders no citations row when a turn has none', () => {
    render(<ChatTurn turn={turn({ speaker: 'editor', text: 'no cites' })} />);
    expect(screen.queryByTestId('bp-msg-citations')).toBeNull();
  });
});

describe('ChatTurn — GROUP E: streaming marker hygiene', () => {
  const bodyOf = (): string =>
    (screen.getByTestId('bp-msg').querySelector('.bp-msg-body')?.textContent ?? '');

  it('never types out a raw [cite:...] marker as it streams — split across chunks or whole', () => {
    // Progressive streamed states: a marker split across deltas must never flash,
    // even one character of it, and the surrounding prose must still render.
    const stages = [
      { text: 'It lands', visible: 'It lands', hidden: '[cite' },
      { text: 'It lands [', visible: 'It lands', hidden: '[' },
      { text: 'It lands [ci', visible: 'It lands', hidden: '[ci' },
      { text: 'It lands [cite:manuscript', visible: 'It lands', hidden: 'cite' },
      { text: 'It lands [cite:manuscript:b7]', visible: 'It lands', hidden: '[cite' },
      { text: 'It lands [cite:manuscript:b7] hard.', visible: 'hard.', hidden: '[cite' },
    ];
    for (const stage of stages) {
      const { unmount } = render(<ChatTurn turn={liveTurn({ text: stage.text })} />);
      const body = bodyOf();
      expect(body).toContain(stage.visible);
      expect(body).not.toContain(stage.hidden);
      expect(body).not.toMatch(/\[cite/);
      unmount();
    }
  });

  it('keeps a real (non-cite) trailing bracket — only citation markers are held back', () => {
    render(<ChatTurn turn={liveTurn({ text: 'the room went quiet [' })} />);
    // "[" is a prefix of "[cite:", so mid-stream it is held back (honest).
    expect(bodyOf()).toBe('the room went quiet ');
  });

  it('a persisted (already-clean) turn renders its text verbatim — no stripping', () => {
    render(<ChatTurn turn={turn({ speaker: 'editor', text: 'a bracketed aside [see below]' })} />);
    expect(bodyOf()).toContain('[see below]');
  });
});

describe('ChatTurn — Phase 3 kind dispatch (Task 9 audit)', () => {
  it('an UNKNOWN kind renders the safe prose fallback row — never throws', () => {
    // A future phase's kind (or corrupt data) must not crash the transcript.
    const weird = turn({
      speaker: 'writer',
      text: 'a riff from the future',
      kind: 'riff' as TableTurn['kind'],
    });
    render(<ChatTurn turn={weird} />);
    const row = screen.getByTestId('bp-msg');
    expect(row).toHaveTextContent('a riff from the future');
    // and it is NOT a slip surface
    expect(screen.queryByTestId('bp-slip')).toBeNull();
    expect(screen.queryByTestId('bp-slip-drafting')).toBeNull();
  });

  it('a missing kind (legacy row) defaults to text prose', () => {
    const legacy = turn({ speaker: 'editor', text: 'old row' });
    delete (legacy as Partial<TableTurn>).kind;
    render(<ChatTurn turn={legacy} />);
    expect(screen.getByTestId('bp-msg')).toHaveTextContent('old row');
  });
});

describe('ChatTurn — Phase 4 riff legs + pitch slips', () => {
  it('renders a riff leg as indented prose in the speaker ink with a NON-HUE leg marker', () => {
    const leg = turn({
      speaker: 'editor',
      kind: 'riff',
      text: 'What if she hesitates first?',
      payload: { reply_to: 1, segment: 1, leg: 1 },
    });
    render(<ChatTurn turn={leg} />);
    const msg = screen.getByTestId('bp-msg');
    // speaker ink + the indented riff-leg treatment
    expect(msg).toHaveClass('bp-msg-editor');
    expect(msg).toHaveClass('bp-msg--riff-leg');
    // a text/shape leg marker (never colour alone) names which leg it is
    expect(within(msg).getByTestId('bp-riff-leg-mark')).toHaveTextContent(/leg 1/i);
    // a riff leg is PROSE, not a slip
    expect(within(msg).getByText(/she hesitates/)).toBeInTheDocument();
    expect(screen.queryByTestId('bp-pitch-slip')).toBeNull();
  });

  it('a later-pass riff leg names its pass in the marker', () => {
    const leg = turn({
      speaker: 'writer',
      kind: 'riff',
      text: 'Colder still.',
      payload: { reply_to: 1, segment: 2, leg: 2 },
    });
    render(<ChatTurn turn={leg} />);
    expect(screen.getByTestId('bp-riff-leg-mark')).toHaveTextContent(/pass 2/i);
  });

  it('renders a pending riff_pitch as a PITCH slip with Take / Your turn… / Decline', () => {
    const pitch = turn({
      speaker: 'writer',
      kind: 'riff_pitch',
      text: 'Open on the phone already ringing.',
      payload: { label: 'Cold open', reply_to: 1, segment: 1, state: 'pending' },
    });
    render(<ChatTurn turn={pitch} projectId="p1" />);
    const slip = screen.getByTestId('bp-pitch-slip');
    expect(within(slip).getByText('Pitch')).toBeInTheDocument();
    expect(within(slip).getByText('Cold open')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-body')).toHaveTextContent('phone already ringing');
    // all three actions while pending
    expect(within(slip).getByTestId('bp-pitch-take')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-steer')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-decline')).toBeInTheDocument();
  });

  it('a DECLINED riff_pitch renders an honest receipt with EXACTLY zero actions', () => {
    const pitch = turn({
      speaker: 'writer',
      kind: 'riff_pitch',
      text: 'Cut it.',
      payload: { label: 'Trim', reply_to: 1, state: 'declined', decided_at: '2026-07-11T00:00:00.000Z' },
    });
    render(<ChatTurn turn={pitch} projectId="p1" />);
    expect(screen.queryByTestId('bp-pitch-slip')).toBeNull();
    const receipt = screen.getByTestId('bp-pitch-receipt');
    expect(receipt).toHaveAttribute('data-state', 'declined');
    expect(receipt).toHaveTextContent(/declined/i);
    // a decided pitch shows no action buttons (receipt only)
    expect(within(receipt).queryByRole('button')).toBeNull();
  });

  it('a TAKEN riff_pitch offers a "view proposal →" jump wired to its proposal_seq', () => {
    const onGotoProposal = vi.fn();
    const pitch = turn({
      speaker: 'writer',
      kind: 'riff_pitch',
      text: 'Take it.',
      payload: { label: 'Cold open', reply_to: 1, state: 'taken', proposal_seq: 9 },
    });
    render(<ChatTurn turn={pitch} projectId="p1" onGotoProposal={onGotoProposal} />);
    const receipt = screen.getByTestId('bp-pitch-receipt');
    expect(receipt).toHaveAttribute('data-state', 'taken');
    fireEvent.click(within(receipt).getByTestId('bp-pitch-viewprop'));
    expect(onGotoProposal).toHaveBeenCalledWith(9);
  });
});

describe('ChatTurn — J4/M: finalized-slip data-seq wrapper + registry drafting label', () => {
  it('J4: a finalized slip renders inside a data-seq wrapper so a thread jump can find + flash it', () => {
    // A generated proposal turn (the "view proposal →" jump target) — without a
    // data-seq wrapper on the finalized slip, gotoProposal's [data-seq] query found
    // nothing and the jump silently no-oped.
    const proposal = turn({
      speaker: 'writer',
      kind: 'proposal',
      seq: 9,
      payload: { state: 'pending', matched_text: 'old line', new_text: 'new line' },
    });
    render(<ChatTurn turn={proposal} projectId="p1" />);
    const wrapper = document.querySelector('[data-seq="9"]');
    expect(wrapper).not.toBeNull();
    // the finalized slip lives inside that jump-targetable wrapper
    expect(wrapper).toContainElement(screen.getByTestId('bp-slip'));
  });

  it('J4: a finalized pitch slip is likewise wrapped in a data-seq anchor', () => {
    const pitch = turn({
      speaker: 'writer', kind: 'riff_pitch', seq: 12,
      text: 'Open cold.', payload: { label: 'Cold open', reply_to: 1, state: 'pending' },
    });
    render(<ChatTurn turn={pitch} projectId="p1" />);
    const wrapper = document.querySelector('[data-seq="12"]');
    expect(wrapper).not.toBeNull();
    expect(wrapper).toContainElement(screen.getByTestId('bp-pitch-slip'));
  });

  it('M: a streaming slip reads its "drafting…" label from the registry (no shadow map)', () => {
    // proposal → "drafting a fix…", append_proposal → "continuing…" — sourced
    // from SLIP_KIND_REGISTRY, so ChatTurn can never drift from it.
    const p = liveTurn({ speaker: 'writer', kind: 'proposal', text: '', done: false });
    const { unmount } = render(<ChatTurn turn={p} projectId="p1" />);
    expect(screen.getByTestId('bp-slip-drafting')).toHaveTextContent(/drafting a fix/i);
    unmount();
    render(<ChatTurn turn={liveTurn({ speaker: 'writer', kind: 'append_proposal', done: false })} projectId="p1" />);
    expect(screen.getByTestId('bp-slip-drafting')).toHaveTextContent(/continuing/i);
  });

  it('M: a streaming fact slip (no registry drafting label) falls back to the generic "drafting…"', () => {
    render(<ChatTurn turn={liveTurn({ speaker: 'editor', kind: 'fact', done: false })} projectId="p1" />);
    expect(screen.getByTestId('bp-slip-drafting')).toHaveTextContent(/^drafting…$/i);
  });
});

describe('ChatTurn — Fix G: dismissed is render-derived, not seeded once', () => {
  it('flips from a live Dismiss control to the "· dismissed" tag on a plain re-render when the payload state changes', () => {
    const live = turn({ speaker: 'editor', text: 'It lands.' });
    const { rerender } = render(<ChatTurn turn={live} projectId="p1" />);
    // Payload carries no state yet — the row is dismissable and shows the
    // live control, not a seeded-once snapshot.
    expect(screen.getByTestId(`bp-turn-dismiss-${live.seq}`)).toBeInTheDocument();
    expect(screen.queryByTestId(`bp-turn-dismissed-${live.seq}`)).toBeNull();

    // Same component instance, same seq — only the payload state flips (as it
    // would after a dismiss elsewhere / a stream reconcile / a refetch). A
    // seed-once `useState` would never see this; a render-derived value must.
    const dismissedElsewhere = turn({
      speaker: 'editor',
      text: 'It lands.',
      payload: { state: 'dismissed' },
    });
    rerender(<ChatTurn turn={dismissedElsewhere} projectId="p1" />);

    expect(screen.queryByTestId(`bp-turn-dismiss-${live.seq}`)).toBeNull();
    expect(screen.getByTestId(`bp-turn-dismissed-${live.seq}`)).toBeInTheDocument();
  });
});
