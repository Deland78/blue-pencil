/**
 * useOutlineAutosave (GW 3.8) — debounced whole-document autosave for the outline.
 *
 * BlockNote emits a change on every keystroke/structural edit; this hook coalesces
 * a burst into a SINGLE trailing `PUT /…/outline` (last-write-wins — the outline is
 * planning scaffolding, not the manuscript, so there is no CAS token). It exposes a
 * `flush()` the editor calls on unmount / project switch so an in-flight edit is
 * never dropped, and a `saveState` for the unobtrusive status line.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { saveOutline, type OutlineBlock } from '../api';

export type SaveState = 'idle' | 'saving' | 'saved' | 'error';

export interface OutlineAutosave {
  /** Queue the latest document; a save fires after the debounce settles. */
  schedule: (blocks: OutlineBlock[]) => void;
  /** Save any pending document now (unmount / project switch). No-op if none. */
  flush: () => void;
  saveState: SaveState;
}

const DEFAULT_DELAY_MS = 800;

export function useOutlineAutosave(
  projectId: string,
  delay: number = DEFAULT_DELAY_MS,
): OutlineAutosave {
  const [saveState, setSaveState] = useState<SaveState>('idle');
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<OutlineBlock[] | null>(null);
  // Guards against a resolved save from a superseded flush clobbering a newer
  // state — only the latest save's result may set saved/error.
  const seq = useRef(0);

  const flush = useCallback(() => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    const blocks = pending.current;
    if (blocks === null) return;   // nothing queued — a no-op flush
    pending.current = null;
    const mine = ++seq.current;
    setSaveState('saving');
    void saveOutline(projectId, blocks)
      .then(() => {
        if (seq.current === mine) setSaveState('saved');
      })
      .catch(() => {
        if (seq.current === mine) setSaveState('error');
      });
  }, [projectId]);

  const schedule = useCallback(
    (blocks: OutlineBlock[]) => {
      pending.current = blocks;
      setSaveState('saving');
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(flush, delay);
    },
    [flush, delay],
  );

  // Flush on unmount (and when the project changes, which recreates `flush`),
  // so a pending edit is written before the surface goes away.
  useEffect(() => () => flush(), [flush]);

  return { schedule, flush, saveState };
}
