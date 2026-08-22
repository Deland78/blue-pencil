/**
 * QueueCard (Phase 3, Task 10) — one proposed fact in the canon review queue.
 *
 * Nothing enters canon silently: every card shows WHERE the fact came from, and
 * is honest about its risks. A quote the extractor couldn't verify verbatim
 * wears an "unverified quote" badge. A dedupe hint names WHOSE existing fact it
 * resembles — which may be a DIFFERENT entity than this one (§8), so we render
 * the hinted fact's own entity name, never this card's. A supersede dead-end
 * (`blocked_reason`) shows the reason, disables Approve (a disabled control with
 * a visible reason is not a dead control), and still offers Reject.
 *
 * The three decisions (approve / reject / edit-then-repropose) are lifted to the
 * rail, which owns the in-flight guard + server-reason surfacing; this card only
 * renders state and collects the edit/reason inputs.
 */
import { useState } from 'react';
import type { QueuedFact, CanonImportance } from './api';
import { entityLabel, IMPORTANCE_OPTIONS } from './canonFormat';

const SOURCE_LABELS: Record<string, string> = {
  concept: 'concept',
  draft: 'draft',
  manual: 'you typed it',
  continuity: 'continuity check',
  migration: 'imported',
};

export interface QueueCardProps {
  item: QueuedFact;
  /** The decision currently in flight for this fact (locks the buttons). */
  busy: 'approve' | 'reject' | 'edit' | null;
  /** The server's reason string for a failed decision (409 / 404 / 422). */
  error: string | null;
  onApprove: (factId: string) => void;
  onReject: (factId: string, reason?: string) => void;
  onEdit: (
    factId: string,
    body: { text: string; entity_name?: string; importance?: string },
  ) => void;
}

export function QueueCard({ item, busy, error, onApprove, onReject, onEdit }: QueueCardProps) {
  const [rejectOpen, setRejectOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [editOpen, setEditOpen] = useState(false);
  const [text, setText] = useState(item.text);
  const [entityName, setEntityName] = useState(item.entity_name ?? '');
  const [importance, setImportance] = useState<CanonImportance>(item.importance ?? 'normal');

  const blocked = !!item.blocked_reason;
  const anyBusy = busy !== null;
  const hint = item.dedupe_hint_fact;

  const submitEdit = () => {
    const t = text.trim();
    if (!t || anyBusy) return;
    onEdit(item.id, {
      text: t,
      entity_name: entityName.trim() || undefined,
      importance,
    });
  };

  return (
    <div className="bp-queue-card" data-testid="bp-queue-card" data-fact-id={item.id}>
      <div className="bp-queue-top">
        <span className="bp-queue-entity">{entityLabel(item.entity_name, item.entity_type)}</span>
        <span className="bp-queue-status">proposed</span>
        {!item.quote_verified && (
          <span
            className="bp-queue-unverified"
            data-testid="bp-unverified-badge"
            title="The supporting quote wasn't found verbatim in the source."
          >
            unverified quote
          </span>
        )}
      </div>

      <p className="bp-queue-text">{item.text}</p>

      {item.source && (
        <div className="bp-queue-source">
          source: <span className="bp-queue-source-kind">{SOURCE_LABELS[item.source.kind] ?? item.source.kind}</span>
          {item.source.ref ? <span className="bp-queue-source-ref"> · {item.source.ref}</span> : null}
        </div>
      )}

      {hint && (
        <div className="bp-queue-hint" data-testid="bp-dedupe-hint">
          similar to: <b>{entityLabel(hint.entity_name, hint.entity_type ?? item.entity_type)}</b>
          {' — '}
          <span className="bp-queue-hint-snip">{hint.text}</span>
        </div>
      )}

      {blocked && (
        <div className="bp-queue-blocked" data-testid="bp-blocked-reason" role="note">
          {item.blocked_reason}
        </div>
      )}

      {error && (
        <p className="bp-queue-error" data-testid="bp-fact-error" role="alert">
          {error}
        </p>
      )}

      {!editOpen && !rejectOpen && (
        <div className="bp-queue-actions">
          <button
            type="button"
            className="bp-issue-btn bp-issue-btn-primary"
            onClick={() => onApprove(item.id)}
            disabled={blocked || anyBusy}
            title={blocked ? (item.blocked_reason ?? undefined) : undefined}
            aria-busy={busy === 'approve'}
          >
            {busy === 'approve' ? 'Approving…' : 'Approve'}
          </button>
          <button
            type="button"
            className="bp-issue-btn"
            onClick={() => setEditOpen(true)}
            disabled={anyBusy}
          >
            Edit…
          </button>
          <button
            type="button"
            className="bp-issue-btn"
            onClick={() => setRejectOpen(true)}
            disabled={anyBusy}
          >
            Reject
          </button>
        </div>
      )}

      {editOpen && (
        <div className="bp-queue-edit">
          <textarea
            className="bp-issue-reason-input"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            aria-label="Corrected fact text"
          />
          <div className="bp-queue-edit-fields">
            <input
              className="bp-issue-reason-input"
              value={entityName}
              onChange={(e) => setEntityName(e.target.value)}
              placeholder="Entity name (optional)"
              aria-label="Entity name"
            />
            <select
              className="bp-queue-importance"
              value={importance}
              onChange={(e) => setImportance(e.target.value as CanonImportance)}
              aria-label="Importance"
            >
              {IMPORTANCE_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
          <div className="bp-queue-edit-actions">
            <button
              type="button"
              className="bp-issue-btn bp-issue-btn-primary"
              onClick={submitEdit}
              disabled={anyBusy || !text.trim()}
              aria-busy={busy === 'edit'}
            >
              {busy === 'edit' ? 'Saving…' : 'Save & re-propose'}
            </button>
            <button
              type="button"
              className="bp-issue-btn"
              onClick={() => {
                setEditOpen(false);
                setText(item.text);
                setEntityName(item.entity_name ?? '');
                setImportance(item.importance ?? 'normal');
              }}
              disabled={anyBusy}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {rejectOpen && (
        <div className="bp-queue-reject">
          <textarea
            className="bp-issue-reason-input"
            placeholder="Why reject this? (optional — logged so extraction learns your bar)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={2}
            aria-label="Reject reason"
          />
          <div className="bp-queue-edit-actions">
            <button
              type="button"
              className="bp-issue-btn bp-issue-btn-primary"
              onClick={() => onReject(item.id, reason.trim() || undefined)}
              disabled={anyBusy}
              aria-busy={busy === 'reject'}
            >
              {busy === 'reject' ? 'Rejecting…' : 'Reject fact'}
            </button>
            <button
              type="button"
              className="bp-issue-btn"
              onClick={() => {
                setRejectOpen(false);
                setReason('');
              }}
              disabled={anyBusy}
            >
              Keep it
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
