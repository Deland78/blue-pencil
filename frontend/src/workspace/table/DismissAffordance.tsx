/**
 * DismissAffordance (GW3 Phase 5, DM1) — the desk-side "dismiss with reason"
 * control shared by a chat leg (ChatTurn) and the editor's letter (LetterSlip).
 *
 * A dismiss is INFORMATIONAL feedback: the writer marks a turn as "not useful",
 * optionally saying why. The backend claims a `dismissed` state (the 409/UI
 * source of truth), resolves the ledger row, stores the reason, and Haiku maps
 * the reason onto a category. Here we render:
 *  - a small "Dismiss" button that expands to an optional-reason input;
 *  - once dismissed (server state OR this session's optimistic flip), a quiet
 *    "· dismissed" tag and NO control — no dead button.
 *
 * CVD-safe: the dismissed state reads from a text tag, never colour alone.
 */
import { useState } from 'react';

import { ManuscriptApiError, dismissTableTurn, errText } from '../api';

export interface DismissAffordanceProps {
  projectId?: string;
  seq: number;
  /** True when the turn already carries payload.state === 'dismissed'. */
  dismissed: boolean;
  /** Called after a successful dismiss so the parent can mute the turn. */
  onDismissed: () => void;
}

export function DismissAffordance({
  projectId,
  seq,
  dismissed,
  onDismissed,
}: DismissAffordanceProps): React.ReactElement | null {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (dismissed) {
    return (
      <span className="bp-turn-dismissed" data-testid={`bp-turn-dismissed-${seq}`}>
        · dismissed
      </span>
    );
  }
  // No project id → the endpoint is project-scoped; render nothing rather than a
  // control that can't act.
  if (!projectId) return null;

  const doDismiss = async (): Promise<void> => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await dismissTableTurn(projectId, seq, reason.trim() || undefined);
      onDismissed();
    } catch (err) {
      // The turn is already dismissed server-side (payload.state is
      // authoritative — Binding 10): reconcile quietly rather than erroring,
      // same precedent as `pitchConflictState` settling-from-the-409.
      if (err instanceof ManuscriptApiError && err.status === 409) {
        onDismissed();
        return;
      }
      setError(errText(err, "Couldn't dismiss this."));
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <button
        type="button"
        className="bp-turn-dismiss-btn"
        data-testid={`bp-turn-dismiss-${seq}`}
        onClick={() => setOpen(true)}
      >
        Dismiss
      </button>
    );
  }

  return (
    <span className="bp-turn-dismiss-form" data-testid={`bp-turn-dismiss-form-${seq}`}>
      <input
        className="bp-turn-dismiss-reason"
        data-testid={`bp-turn-dismiss-reason-${seq}`}
        placeholder="why? (optional)"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        maxLength={500}
        disabled={busy}
        aria-label="Dismissal reason (optional)"
        onKeyDown={(e) => {
          if (e.key === 'Enter') void doDismiss();
          if (e.key === 'Escape') setOpen(false);
        }}
      />
      <button
        type="button"
        className="bp-turn-dismiss-confirm"
        data-testid={`bp-turn-dismiss-confirm-${seq}`}
        onClick={() => void doDismiss()}
        disabled={busy}
        aria-busy={busy}
      >
        {busy ? 'Dismissing…' : 'Dismiss'}
      </button>
      <button
        type="button"
        className="bp-turn-dismiss-cancel"
        onClick={() => setOpen(false)}
        disabled={busy}
      >
        Cancel
      </button>
      {error && (
        <span className="bp-turn-dismiss-error" role="alert">
          {error}
        </span>
      )}
    </span>
  );
}
