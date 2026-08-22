/**
 * EditableTitle (GW 3.8 PR2) — inline rename for the story title. It lives in the
 * always-visible top-bar breadcrumb so the writer can rename from ANY galley tab
 * (Concept / Outline / Manuscript), not only the one whose header shows the title.
 * Click the pencil to edit; Enter or blur commits, Escape cancels. A blank title is
 * refused (the story keeps its name); a failed save surfaces an error and keeps the
 * editor open so the typed name is never lost.
 *
 * Single commit path: Enter and blur both call `commit()`, guarded by `committing`
 * so a blur that fires while a save is in flight can't trigger a second rename
 * (React does not fire onBlur when the input unmounts on success). Escape sets
 * `cancelled` so its blur is a no-op.
 */
import { useEffect, useRef, useState } from 'react';
import { errText } from './api';

export interface EditableTitleProps {
  title: string;
  /** False while the project is still loading — the rename affordance is hidden. */
  canEdit: boolean;
  /** Persist the new (trimmed, non-blank, changed) title. Rejects on failure. */
  onRename: (title: string) => Promise<void>;
}

export function EditableTitle({ title, canEdit, onRename }: EditableTitleProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(title);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const committing = useRef(false);   // re-entrancy guard (Enter → blur double-fire)
  const cancelled = useRef(false);    // Escape's blur is a no-op

  useEffect(() => {
    if (editing) inputRef.current?.select();
  }, [editing]);

  const open = () => {
    if (!canEdit) return;
    setDraft(title);
    setError(null);
    cancelled.current = false;
    setEditing(true);
  };

  const close = () => {
    committing.current = false;
    setSaving(false);
    setError(null);
    setEditing(false);
  };

  const commit = async () => {
    if (committing.current) return;
    const next = draft.trim();
    if (!next) {
      setError('A story needs a title.');
      inputRef.current?.focus();
      return;
    }
    if (next === title) { close(); return; }   // unchanged — nothing to save
    committing.current = true;
    setSaving(true);
    setError(null);
    try {
      await onRename(next);
      close();
    } catch (err) {
      committing.current = false;
      setSaving(false);
      setError(errText(err));                   // keep editing; typed name intact
      inputRef.current?.focus();
    }
  };

  const onBlur = () => {
    if (cancelled.current) { cancelled.current = false; return; }
    void commit();
  };

  if (!editing) {
    return (
      <span className="bp-edit-title">
        <b>{title}</b>
        {canEdit && (
          <button
            type="button"
            className="bp-edit-title-btn"
            data-testid="bp-title-edit"
            aria-label={`Rename “${title}”`}
            onClick={open}
          >
            ✎
          </button>
        )}
      </span>
    );
  }

  return (
    <span className="bp-edit-title bp-editing">
      <input
        ref={inputRef}
        className="bp-edit-title-input"
        data-testid="bp-title-input"
        value={draft}
        disabled={saving}
        size={Math.max(draft.length, 8)}
        aria-label="Story title"
        onChange={(e) => setDraft(e.target.value)}
        onBlur={onBlur}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); void commit(); }
          else if (e.key === 'Escape') {
            e.preventDefault();
            cancelled.current = true;
            close();
          }
        }}
      />
      {error && <span className="bp-edit-title-error" role="alert">{error}</span>}
    </span>
  );
}
