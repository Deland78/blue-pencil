/**
 * OutlineEditor (GW 3.8) — the Outline tab: a BlockNote free-form outliner that
 * replaces the hand-rolled `OutlineGalleyDoc`.
 *
 * WorkFlowy-style nested bullets with drag-reorder/reparent, Tab/Shift+Tab nesting,
 * Enter-siblings and collapse — all from BlockNote's block tree — plus a per-line
 * status chip (see `outlineSchema`). Edits autosave whole-document (debounced, one
 * trailing PUT, last-write-wins); there are no Save/Cancel buttons.
 *
 * The load path uses `useGalleyDoc` for the same cross-project guard the other
 * galley docs use (a slow load for project A must never land in B). The editor is
 * split into `OutlineBoard` so `useCreateBlockNote` can seed `initialContent` from
 * the loaded blocks — BlockNote reads `initialContent` ONLY at creation, so the
 * board is keyed by projectId and mounts only after the load resolves.
 *
 * FRESH START (spec §2): existing projects load an empty outline (no `beats` read);
 * an empty outline seeds one empty bullet the writer types into.
 *
 * License: `@blocknote/core|react|mantine` (MPL-2.0) only — never `@blocknote/xl-*`.
 */
import { useRef, useState } from 'react';
import { BlockNoteView } from '@blocknote/mantine';
import { useCreateBlockNote, useEditorChange } from '@blocknote/react';
import { ErrorBoundary } from '../ErrorBoundary';
import { getOutline, type OutlineBlock } from '../api';
import { outlineSchema } from './outlineSchema';
import {
  buildOutlineNumbers,
  numbersEqual,
  OutlineNumberContext,
  type NumberedBlock,
} from './outlineNumbering';
import { useGalleyDoc } from './useGalleyDoc';
import { useOutlineAutosave, type SaveState } from './useOutlineAutosave';
import {
  toOutlineItems,
  nonOutlineBlockIds,
  type OutlinePartialBlock,
} from './outlineNormalize';

export interface OutlineEditorProps {
  projectId: string;
}

const SAVE_COPY: Readonly<Record<SaveState, string>> = {
  idle: '',
  saving: 'Saving…',
  saved: 'Saved',
  error: "Couldn't save — retry by editing again",
};

/** One empty bullet — the empty-outline starting line (BlockNote forbids an empty
 *  `initialContent`, and this reads as an intentional "type here" affordance). */
const EMPTY_OUTLINE: OutlinePartialBlock[] = [{ type: 'outlineItem' }];

function OutlineBoard({ projectId, initial }: { projectId: string; initial: OutlineBlock[] }) {
  const autosave = useOutlineAutosave(projectId);
  const editor = useCreateBlockNote({
    schema: outlineSchema,
    initialContent: initial.length ? toOutlineItems(initial) : EMPTY_OUTLINE,
  });
  // Re-entrancy guard: converting a block re-fires onChange; don't recurse.
  const normalizing = useRef(false);
  // Hierarchical line numbers (UAT #2), keyed by block id. Recomputed on every
  // change but only committed when the STRUCTURE moved — plain typing leaves the
  // map identical, so no line re-renders just because text changed.
  const [numbers, setNumbers] = useState<Map<string, string>>(() =>
    buildOutlineNumbers(editor.document as unknown as NumberedBlock[]),
  );

  // Every content/structure change queues a debounced whole-document save — AND
  // keeps every line an `outlineItem`. BlockNote creates a `paragraph` on Enter and
  // as the empty-doc fallback; a paragraph has no status chip, no bullet, and no
  // `data-pid` (so no collapse and no select-to-quote). Convert any stray block to
  // an outlineItem (content is preserved) so a keyboard-built outline behaves like
  // one — this also heals a legacy all-paragraph outline the first time it loads.
  useEditorChange((ed) => {
    if (!normalizing.current) {
      const strays = nonOutlineBlockIds(ed.document as unknown as Parameters<typeof nonOutlineBlockIds>[0]);
      if (strays.length) {
        normalizing.current = true;
        try {
          for (const id of strays) editor.updateBlock(id, { type: 'outlineItem' });
        } finally {
          normalizing.current = false;
        }
      }
    }
    // Renumber from the live tree; commit only when a line's number actually moved.
    const next = buildOutlineNumbers(editor.document as unknown as NumberedBlock[]);
    setNumbers((prev) => (numbersEqual(prev, next) ? prev : next));
    autosave.schedule(editor.document as unknown as OutlineBlock[]);
  }, editor);

  return (
    <>
      <div className="gw-outline-savestate" role="status" aria-live="polite">
        {SAVE_COPY[autosave.saveState]}
      </div>
      {/* A plain outliner: no slash menu / formatting toolbar; keep the side menu
          (drag handle) for reorder-and-reparent. The number context feeds each
          line its hierarchical number (UAT #2). */}
      <OutlineNumberContext.Provider value={numbers}>
        <BlockNoteView
          editor={editor}
          slashMenu={false}
          formattingToolbar={false}
          data-gw-outline=""
        />
      </OutlineNumberContext.Provider>
    </>
  );
}

export function OutlineEditor({ projectId }: OutlineEditorProps) {
  const { data, loading, error, retry } = useGalleyDoc(projectId, getOutline);

  // Review fix (project-switch race): useGalleyDoc resets `loading`/`data` only
  // inside its post-commit effect, so on the render where `projectId` just changed
  // it still returns the PREVIOUS project's data with loading=false. Rendering the
  // loaded branch then would briefly show project A's outline under B and mount a
  // throwaway BlockNote editor seeded (via `key`) with A's blocks. Treat a
  // just-changed projectId as still-loading (React's "reset state when a prop
  // changes" pattern) until the hook's effect catches up next render.
  const lastProjectId = useRef(projectId);
  const switched = lastProjectId.current !== projectId;
  lastProjectId.current = projectId;

  if (loading || switched) {
    return (
      <article className="bp-paper bp-galley-paper bp-outline-doc" data-doc="outline">
        <div className="bp-galley-skel" data-testid="bp-outline-loading" aria-busy="true">
          <span className="bp-skel-line bp-w-40" />
          <span className="bp-skel-line bp-w-80" />
          <span className="bp-skel-line bp-w-60" />
        </div>
      </article>
    );
  }

  if (error) {
    return (
      <article className="bp-paper bp-galley-paper bp-outline-doc" data-doc="outline">
        <div className="bp-galley-docerror" role="alert" data-testid="bp-outline-error">
          <p className="bp-galley-docerror-lead">The outline wouldn't load.</p>
          <p className="bp-detail">{error}</p>
          <button type="button" className="bp-ms-linkbtn" onClick={retry}>Try again</button>
        </div>
      </article>
    );
  }

  return (
    <article className="bp-paper bp-galley-paper bp-outline-doc" data-doc="outline">
      <header className="bp-ms-head bp-outline-head">
        <div className="bp-kicker">Outline</div>
        <h1>The Outline</h1>
      </header>
      {/* Keyed by projectId: a project switch remounts with fresh initialContent.
          Wrapped like the manuscript editor so a BlockNote mount failure (e.g. a
          future schema drift on stored outline_blocks) is contained, not a galley
          crash. */}
      <ErrorBoundary label="The outline">
        <OutlineBoard key={projectId} projectId={projectId} initial={data ?? []} />
      </ErrorBoundary>
    </article>
  );
}
