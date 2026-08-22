import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';

import { PitchSlip } from './PitchSlip';
import type { TableTurn } from '../api';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    takePitch: vi.fn(),
    declinePitch: vi.fn(),
  };
});

const takeMock = api.takePitch as unknown as ReturnType<typeof vi.fn>;
const declineMock = api.declinePitch as unknown as ReturnType<typeof vi.fn>;

function pitch(overrides: Partial<TableTurn> = {}): TableTurn {
  return {
    id: 'pitch-1',
    project_id: 'p1',
    seq: 4,
    speaker: 'writer',
    kind: 'riff_pitch',
    text: 'Open on the phone already ringing.',
    quotes: [],
    addressed: null,
    created_at: '2026-07-11T00:00:00.000Z',
    payload: { label: 'Cold open', reply_to: 1, segment: 1, state: 'pending' },
    ...overrides,
  };
}

beforeEach(() => {
  takeMock.mockReset();
  declineMock.mockReset();
});

describe('PitchSlip — pending card + decisions', () => {
  it('renders the pending card with Take / Your turn… / Decline', () => {
    render(<PitchSlip turn={pitch()} projectId="p1" />);
    const slip = screen.getByTestId('bp-pitch-slip');
    expect(within(slip).getByText('Pitch')).toBeInTheDocument();
    expect(within(slip).getByText('Cold open')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-body')).toHaveTextContent('phone already ringing');
    expect(within(slip).getByTestId('bp-pitch-take')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-steer')).toBeInTheDocument();
    expect(within(slip).getByTestId('bp-pitch-decline')).toBeInTheDocument();
  });

  it('Take with a job_id fires onPitchTaken and settles to the taken receipt', async () => {
    takeMock.mockResolvedValue({ job_id: 'prop-9', turn_seq: 4 });
    const onPitchTaken = vi.fn();
    const onPitchStalled = vi.fn();
    render(<PitchSlip turn={pitch()} projectId="p1" onPitchTaken={onPitchTaken} onPitchStalled={onPitchStalled} />);
    fireEvent.click(screen.getByTestId('bp-pitch-take'));
    await waitFor(() => expect(takeMock).toHaveBeenCalledWith('p1', 4));
    await waitFor(() => expect(onPitchTaken).toHaveBeenCalledWith('prop-9'));
    expect(onPitchStalled).not.toHaveBeenCalled();
    expect(screen.getByTestId('bp-pitch-receipt')).toHaveAttribute('data-state', 'taken');
  });

  it('B2: Take with a NULL job_id calls onPitchStalled(turn_seq) and softens the receipt (no "drafting…" forever)', async () => {
    takeMock.mockResolvedValue({ job_id: null, turn_seq: 4 });
    const onPitchTaken = vi.fn();
    const onPitchStalled = vi.fn();
    render(<PitchSlip turn={pitch()} projectId="p1" onPitchTaken={onPitchTaken} onPitchStalled={onPitchStalled} />);
    fireEvent.click(screen.getByTestId('bp-pitch-take'));
    await waitFor(() => expect(onPitchStalled).toHaveBeenCalledWith(4));
    expect(onPitchTaken).not.toHaveBeenCalled();
    const receipt = screen.getByTestId('bp-pitch-receipt');
    expect(receipt).toHaveAttribute('data-state', 'taken');
    // honest copy — it does NOT claim the Writer is drafting it right now
    expect(receipt).not.toHaveTextContent(/drafting it/i);
    expect(receipt).toHaveTextContent(/will start when the table/i);
  });

  it('Decline flips to a declined receipt with no actions', async () => {
    declineMock.mockResolvedValue({ turn: pitch({ payload: { state: 'declined' } }) });
    render(<PitchSlip turn={pitch()} projectId="p1" />);
    fireEvent.click(screen.getByTestId('bp-pitch-decline'));
    await waitFor(() => expect(declineMock).toHaveBeenCalledWith('p1', 4));
    const receipt = await screen.findByTestId('bp-pitch-receipt');
    expect(receipt).toHaveAttribute('data-state', 'declined');
    expect(within(receipt).queryByRole('button')).toBeNull();
  });

  it('a taken pitch WITH proposal_seq offers a "view proposal →" jump (not the stalled copy)', () => {
    const onGotoProposal = vi.fn();
    render(
      <PitchSlip
        turn={pitch({ payload: { label: 'Cold open', reply_to: 1, state: 'taken', proposal_seq: 9 } })}
        projectId="p1"
        onGotoProposal={onGotoProposal}
      />,
    );
    const receipt = screen.getByTestId('bp-pitch-receipt');
    expect(receipt).toHaveAttribute('data-state', 'taken');
    expect(receipt).not.toHaveTextContent(/will start when the table/i);
    fireEvent.click(within(receipt).getByTestId('bp-pitch-viewprop'));
    expect(onGotoProposal).toHaveBeenCalledWith(9);
  });

  it('Steer… delegates up with the riff ROOT seq', () => {
    const onSteerPitch = vi.fn();
    render(<PitchSlip turn={pitch()} projectId="p1" onSteerPitch={onSteerPitch} />);
    fireEvent.click(screen.getByTestId('bp-pitch-steer'));
    expect(onSteerPitch).toHaveBeenCalledWith(1);
  });
});
