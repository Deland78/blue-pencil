/**
 * DismissAffordance (Phase 5, DM1) — the desk-side dismiss-with-reason control,
 * and its wiring into ChatTurn. Only an editor/writer chat leg is dismissable
 * (author/system are not — mirrors the backend claim filter, Binding 10).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return { ...actual, dismissTableTurn: vi.fn() };
});

import * as api from '../api';
import { ManuscriptApiError } from '../api';
import { DismissAffordance } from './DismissAffordance';
import { ChatTurn } from './ChatTurn';
import type { TableTurn } from '../api';

beforeEach(() => vi.clearAllMocks());

function turn(over: Partial<TableTurn> = {}): TableTurn {
  return {
    id: 't1',
    project_id: 'p1',
    seq: 5,
    speaker: 'editor',
    kind: 'text',
    text: 'It lands.',
    quotes: [],
    addressed: null,
    created_at: '2026-07-10T12:00:00.000Z',
    ...over,
  };
}

describe('DismissAffordance', () => {
  it('dismisses with an optional reason via the endpoint', async () => {
    vi.mocked(api.dismissTableTurn).mockResolvedValue({
      turn: turn({ payload: { state: 'dismissed' } }),
    });
    const onDismissed = vi.fn();
    render(
      <DismissAffordance projectId="p1" seq={5} dismissed={false} onDismissed={onDismissed} />,
    );

    fireEvent.click(screen.getByTestId('bp-turn-dismiss-5'));
    fireEvent.change(screen.getByTestId('bp-turn-dismiss-reason-5'), {
      target: { value: 'too vague' },
    });
    fireEvent.click(screen.getByTestId('bp-turn-dismiss-confirm-5'));

    await waitFor(() =>
      expect(api.dismissTableTurn).toHaveBeenCalledWith('p1', 5, 'too vague'),
    );
    await waitFor(() => expect(onDismissed).toHaveBeenCalled());
  });

  it('renders a quiet tag and NO control when already dismissed', () => {
    render(<DismissAffordance projectId="p1" seq={5} dismissed onDismissed={() => {}} />);
    expect(screen.getByTestId('bp-turn-dismissed-5')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-turn-dismiss-5')).toBeNull();
  });

  it('renders nothing without a project id (no dead control)', () => {
    const { container } = render(
      <DismissAffordance seq={5} dismissed={false} onDismissed={() => {}} />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('reconciles instead of erroring when the server says already-dismissed (409)', async () => {
    vi.mocked(api.dismissTableTurn).mockRejectedValue(
      new ManuscriptApiError(409, 'already dismissed'),
    );
    const onDismissed = vi.fn();
    render(
      <DismissAffordance projectId="p1" seq={5} dismissed={false} onDismissed={onDismissed} />,
    );

    fireEvent.click(screen.getByTestId('bp-turn-dismiss-5'));
    fireEvent.click(screen.getByTestId('bp-turn-dismiss-confirm-5'));

    await waitFor(() => expect(onDismissed).toHaveBeenCalled());
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('still shows an error for a non-409 failure and does not call onDismissed', async () => {
    vi.mocked(api.dismissTableTurn).mockRejectedValue(new ManuscriptApiError(500, 'server exploded'));
    const onDismissed = vi.fn();
    render(
      <DismissAffordance projectId="p1" seq={5} dismissed={false} onDismissed={onDismissed} />,
    );

    fireEvent.click(screen.getByTestId('bp-turn-dismiss-5'));
    fireEvent.click(screen.getByTestId('bp-turn-dismiss-confirm-5'));

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('server exploded'));
    expect(onDismissed).not.toHaveBeenCalled();
  });

  it('only sends a single request under a rapid double-submit', async () => {
    let resolveDismiss: (value: { turn: TableTurn }) => void = () => {};
    vi.mocked(api.dismissTableTurn).mockReturnValue(
      new Promise((resolve) => {
        resolveDismiss = resolve;
      }),
    );
    const onDismissed = vi.fn();
    render(
      <DismissAffordance projectId="p1" seq={5} dismissed={false} onDismissed={onDismissed} />,
    );

    fireEvent.click(screen.getByTestId('bp-turn-dismiss-5'));
    const confirmBtn = screen.getByTestId('bp-turn-dismiss-confirm-5');
    fireEvent.click(confirmBtn);
    fireEvent.keyDown(screen.getByTestId('bp-turn-dismiss-reason-5'), { key: 'Enter' });
    fireEvent.click(confirmBtn);

    expect(api.dismissTableTurn).toHaveBeenCalledTimes(1);

    resolveDismiss({ turn: turn({ payload: { state: 'dismissed' } }) });
    await waitFor(() => expect(onDismissed).toHaveBeenCalled());
    expect(api.dismissTableTurn).toHaveBeenCalledTimes(1);
  });
});

describe('ChatTurn dismiss wiring (Binding 10)', () => {
  it('shows a dismiss control on an editor chat leg', () => {
    render(<ChatTurn turn={turn({ speaker: 'editor' })} projectId="p1" />);
    expect(screen.getByTestId('bp-turn-dismiss-5')).toBeInTheDocument();
  });

  it('shows a dismiss control on a writer chat leg', () => {
    render(<ChatTurn turn={turn({ speaker: 'writer' })} projectId="p1" />);
    expect(screen.getByTestId('bp-turn-dismiss-5')).toBeInTheDocument();
  });

  it('shows NO dismiss control on an author turn', () => {
    render(<ChatTurn turn={turn({ speaker: 'author' })} projectId="p1" />);
    expect(screen.queryByTestId('bp-turn-dismiss-5')).toBeNull();
  });

  it('shows NO dismiss control on a system turn', () => {
    render(<ChatTurn turn={turn({ speaker: 'system' })} projectId="p1" />);
    expect(screen.queryByTestId('bp-turn-dismiss-5')).toBeNull();
  });

  it('renders the dismissed tag + muted card for an already-dismissed turn', () => {
    render(
      <ChatTurn
        turn={turn({ speaker: 'writer', payload: { state: 'dismissed', reply_to: 1 } })}
        projectId="p1"
      />,
    );
    expect(screen.getByTestId('bp-turn-dismissed-5')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-turn-dismiss-5')).toBeNull();
    expect(screen.getByTestId('bp-msg')).toHaveClass('bp-msg--dismissed');
  });
});
