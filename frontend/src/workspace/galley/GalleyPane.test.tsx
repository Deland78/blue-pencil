/**
 * GalleyPane (GW3 Phase 1, Task 5) — the five-document switcher.
 *
 * Proves the switcher's labels, and the load-bearing invariant that switching
 * away from the manuscript keeps the editor MOUNTED (hidden, not unmounted) and
 * flushes its autosave on the way out — so an edit survives a round-trip and no
 * TipTap position API is ever driven against a display:none editor.
 *
 * The read-only docs call the api on mount, so the module is mocked; the
 * manuscript is passed in as a plain input we can assert persistence against.
 */
import { createRef, useState, type RefObject } from 'react';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, act, waitFor } from '@testing-library/react';
import { GalleyPane, type GalleyDoc, type GalleyPaneHandle } from './GalleyPane';
import type { ConceptDoc, CanonBrowse, DocVersion } from '../api';
import type { ManuscriptSearchHandle } from '../ManuscriptEditor';
import type { ConceptDocEditorHandle } from '../ConceptDocEditor';
import type { DocSearchHandle } from '../DocEditor';
import type { SearchCount } from '../search/searchPlugin';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    getConcept: vi.fn(),
    browseCanon: vi.fn(),
    saveConceptBlocks: vi.fn(),
    createSnapshot: vi.fn(),
    snapshotBeforeReplaceAll: vi.fn(),
  };
});

const getConcept = vi.mocked(api.getConcept);
const browseCanon = vi.mocked(api.browseCanon);

const EMPTY_CONCEPT: ConceptDoc = {
  id: 'c1',
  project_id: 'p1',
  kind: 'concept',
  blocks: [],
  beats: [],
  source_session_ids: [],
  word_count: 0,
  updated_at: '2026-07-11T00:00:00.000Z',
};

const EMPTY_CANON: CanonBrowse = { groups: [], approved_count: 0 };

const DOC_VERSION: DocVersion = {
  id: 'v1', document_id: 'c1', project_id: 'p1', number: 1, name: 'Snapshot 1',
  kind: 'manual', word_count: 0, created_at: '2026-07-11T00:00:00.000Z', blocks: [],
};

/** Stateful harness: GalleyPane is controlled, so the parent owns activeDoc. The
 *  galley now MOUNTS the ConceptDocEditor itself, so every render must supply the
 *  WorkspacePage-owned conceptEditorRef (a createRef in tests). */
function Harness({
  flushEditor,
  conceptEditorRef = createRef<ConceptDocEditorHandle>(),
}: {
  flushEditor: () => Promise<boolean>;
  conceptEditorRef?: RefObject<ConceptDocEditorHandle | null>;
}) {
  const [activeDoc, setActiveDoc] = useState<GalleyDoc>('manuscript');
  return (
    <GalleyPane
      projectId="p1"
      activeDoc={activeDoc}
      onActiveDocChange={setActiveDoc}
      review={null}
      reviewLoading={false}
      reviewError={null}
      reviewRetry={() => {}}
      flushEditor={flushEditor}
      getManuscriptSearch={() => null}
      conceptEditorRef={conceptEditorRef}
    >
      <div data-testid="ms-subtree">
        <input data-testid="ms-field" aria-label="manuscript field" />
      </div>
    </GalleyPane>
  );
}

function renderPane(flushEditor = vi.fn(() => Promise.resolve(true))) {
  render(<Harness flushEditor={flushEditor} />);
  return flushEditor;
}

beforeEach(() => {
  getConcept.mockResolvedValue(EMPTY_CONCEPT);
  browseCanon.mockResolvedValue(EMPTY_CANON);
  vi.mocked(api.saveConceptBlocks).mockResolvedValue(EMPTY_CONCEPT);
  vi.mocked(api.createSnapshot).mockResolvedValue(DOC_VERSION);
  vi.mocked(api.snapshotBeforeReplaceAll).mockResolvedValue(DOC_VERSION);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('GalleyPane — the switcher', () => {
  it('labels the five tabs Manuscript · Outline · Concept · Editor’s Letter · Canon', () => {
    renderPane();
    expect(screen.getByTestId('bp-galley-tab-manuscript')).toHaveTextContent('Manuscript');
    expect(screen.getByTestId('bp-galley-tab-outline')).toHaveTextContent('Outline');
    expect(screen.getByTestId('bp-galley-tab-concept')).toHaveTextContent('Concept');
    expect(screen.getByTestId('bp-galley-tab-letter')).toHaveTextContent("Editor's Letter");
    expect(screen.getByTestId('bp-galley-tab-canon')).toHaveTextContent('Canon');
  });

  it('drops the Continuity tab (UAT #11) — Canon is now the last tab', () => {
    renderPane();
    expect(screen.queryByTestId('bp-galley-tab-continuity')).toBeNull();
    const tabs = Array.from(document.querySelectorAll('[data-testid^="bp-galley-tab-"]'))
      .map((el) => el.getAttribute('data-testid'));
    expect(tabs[tabs.length - 1]).toBe('bp-galley-tab-canon');
  });

  it('opens on the manuscript with the editor visible', () => {
    renderPane();
    expect(screen.getByTestId('bp-galley-tab-manuscript')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('bp-galley-doc-manuscript')).not.toHaveAttribute('hidden');
    expect(screen.getByTestId('ms-field')).toBeInTheDocument();
  });
});

describe('GalleyPane — ARIA tabs contract', () => {
  it('wires roving tabindex, aria-controls, and labelled tabpanels', () => {
    renderPane();
    const ms = screen.getByTestId('bp-galley-tab-manuscript');
    const concept = screen.getByTestId('bp-galley-tab-concept');
    // Roving tabindex: only the active tab is in the tab order.
    expect(ms).toHaveAttribute('tabindex', '0');
    expect(concept).toHaveAttribute('tabindex', '-1');
    // Each tab controls its panel; the panel is labelled by the tab.
    expect(ms).toHaveAttribute('aria-controls', 'bp-galley-panel-manuscript');
    const panel = screen.getByTestId('bp-galley-doc-manuscript');
    expect(panel).toHaveAttribute('role', 'tabpanel');
    expect(panel).toHaveAttribute('id', 'bp-galley-panel-manuscript');
    expect(panel).toHaveAttribute('aria-labelledby', 'bp-galley-tab-manuscript');
  });

  it('ArrowRight / ArrowLeft / Home / End move focus AND selection (automatic activation)', () => {
    renderPane();
    const tablist = screen.getByTestId('bp-galley-tabs');
    const ms = screen.getByTestId('bp-galley-tab-manuscript');
    ms.focus();

    fireEvent.keyDown(tablist, { key: 'ArrowRight' });
    // Outline is now the second tab (between Manuscript and Concept).
    const outline = screen.getByTestId('bp-galley-tab-outline');
    expect(outline).toHaveAttribute('aria-selected', 'true');
    expect(outline).toHaveFocus();
    expect(outline).toHaveAttribute('tabindex', '0');
    // A second ArrowRight reaches the Concept.
    fireEvent.keyDown(tablist, { key: 'ArrowRight' });
    expect(screen.getByTestId('bp-galley-tab-concept')).toHaveAttribute('aria-selected', 'true');

    fireEvent.keyDown(tablist, { key: 'ArrowLeft' });
    expect(screen.getByTestId('bp-galley-tab-outline')).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(tablist, { key: 'ArrowLeft' });
    expect(screen.getByTestId('bp-galley-tab-manuscript')).toHaveAttribute('aria-selected', 'true');

    fireEvent.keyDown(tablist, { key: 'End' });
    // Canon is now the last tab (Continuity tab removed, UAT #11).
    expect(screen.getByTestId('bp-galley-tab-canon')).toHaveAttribute('aria-selected', 'true');
    // Wraps: End is last, ArrowRight wraps to the first.
    fireEvent.keyDown(tablist, { key: 'ArrowRight' });
    expect(screen.getByTestId('bp-galley-tab-manuscript')).toHaveAttribute('aria-selected', 'true');

    fireEvent.keyDown(tablist, { key: 'End' });
    fireEvent.keyDown(tablist, { key: 'Home' });
    expect(screen.getByTestId('bp-galley-tab-manuscript')).toHaveAttribute('aria-selected', 'true');
  });
});

describe('GalleyPane — manuscript stays mounted but hidden across a switch', () => {
  it('flushes the MANUSCRIPT autosave on leaving it (concept→canon does not touch flushEditor)', async () => {
    const flush = renderPane();
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    expect(flush).toHaveBeenCalledTimes(1);
    // Leaving the concept flushes the CONCEPT via its own handle (covered in the
    // symmetric-flush test below) — never the manuscript's flushEditor prop again.
    await screen.findByTestId('bp-concept-editor-slot');
    fireEvent.click(screen.getByTestId('bp-galley-tab-canon'));
    expect(flush).toHaveBeenCalledTimes(1);
  });

  it('mounts the concept editor once and does NOT refetch when returning to it', async () => {
    renderPane();
    // Visit concept → one getConcept.
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    await screen.findByTestId('bp-concept-editor-slot');
    await waitFor(() => expect(getConcept).toHaveBeenCalledTimes(1));
    // Visit canon, then back to concept — the concept stayed mounted (hidden),
    // so it never refetches (and its scroll position survives).
    fireEvent.click(screen.getByTestId('bp-galley-tab-canon'));
    await screen.findByTestId('bp-canon-empty');
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    await screen.findByTestId('bp-concept-editor-slot');
    expect(getConcept).toHaveBeenCalledTimes(1);
    expect(browseCanon).toHaveBeenCalledTimes(1);
  });

  it('J1: a PROGRAMMATIC switchTo (a citation jump) marks the doc visited so it stays mounted after flipping away', async () => {
    const ref = createRef<GalleyPaneHandle>();
    function RefHarness() {
      const [activeDoc, setActiveDoc] = useState<GalleyDoc>('manuscript');
      return (
        <GalleyPane
          ref={ref}
          projectId="p1"
          activeDoc={activeDoc}
          onActiveDocChange={setActiveDoc}
          review={null}
          reviewLoading={false}
          reviewError={null}
          reviewRetry={() => {}}
          flushEditor={vi.fn(() => Promise.resolve(true))}
          getManuscriptSearch={() => null}
          conceptEditorRef={createRef<ConceptDocEditorHandle>()}
        >
          <div data-testid="ms-subtree" />
        </GalleyPane>
      );
    }
    render(<RefHarness />);

    // Jump to a never-visited doc via the imperative handle (what gotoCite drives).
    act(() => ref.current!.switchTo('canon'));
    await screen.findByTestId('bp-canon-empty');

    // Flip back to the manuscript — the canon panel must STAY mounted (hidden),
    // proving the programmatic flip marked it visited (lazy-mount semantics hold).
    act(() => ref.current!.switchTo('manuscript'));
    const canonPanel = screen.getByTestId('bp-galley-doc-canon');
    expect(canonPanel).toHaveAttribute('hidden');
    expect(screen.getByTestId('bp-canon-empty')).toBeInTheDocument();
    // And it was fetched exactly once (never refetched on the round-trip).
    expect(browseCanon).toHaveBeenCalledTimes(1);
  });

  it('J1b: a doc forced active via a BARE activeDoc prop flip (WorkspacePage concept auto-flip) also stays mounted after flipping away', async () => {
    // A parent that drives activeDoc purely by prop — exactly WorkspacePage's
    // concept-first auto-flip (setActiveDoc('concept'), NOT galleyRef.switchTo).
    // Driven via RTL rerender (no switchTo path involved at all).
    const conceptEditorRef = createRef<ConceptDocEditorHandle>();
    function BareHarness({ activeDoc }: { activeDoc: GalleyDoc }) {
      return (
        <GalleyPane
          projectId="p1"
          activeDoc={activeDoc}
          onActiveDocChange={() => {}}
          review={null}
          reviewLoading={false}
          reviewError={null}
          reviewRetry={() => {}}
          flushEditor={vi.fn(() => Promise.resolve(true))}
          getManuscriptSearch={() => null}
          conceptEditorRef={conceptEditorRef}
        >
          <div data-testid="ms-subtree" />
        </GalleyPane>
      );
    }
    const { rerender } = render(<BareHarness activeDoc="manuscript" />);

    // Force Concept active via a bare prop change (no switchTo).
    rerender(<BareHarness activeDoc="concept" />);
    await screen.findByTestId('bp-concept-editor-slot');
    await waitFor(() => expect(getConcept).toHaveBeenCalledTimes(1));

    // Flip back to the manuscript — Concept must STAY mounted (hidden), never
    // unmount-and-refetch (which would lose scroll + undo history). Regression: a
    // bare-forced doc used to be shown-but-unvisited, so it unmounted here.
    rerender(<BareHarness activeDoc="manuscript" />);
    expect(screen.getByTestId('bp-galley-doc-concept')).toHaveAttribute('hidden');
    expect(screen.getByTestId('bp-concept-editor-slot')).toBeInTheDocument();
    expect(getConcept).toHaveBeenCalledTimes(1);
  });

  it('keeps the editor mounted (hidden, not unmounted) so an edit survives a round-trip', async () => {
    renderPane();
    const field = screen.getByTestId('ms-field') as HTMLInputElement;
    fireEvent.change(field, { target: { value: 'a fragile keystroke' } });

    // Leave the manuscript → the subtree is still in the DOM, just hidden.
    fireEvent.click(screen.getByTestId('bp-galley-tab-concept'));
    await screen.findByTestId('bp-concept-editor-slot');
    const wrap = screen.getByTestId('bp-galley-doc-manuscript');
    expect(wrap).toHaveAttribute('hidden');
    // SAME node persisted — never unmounted — so the typed value is intact.
    expect(screen.getByTestId('ms-field')).toBe(field);
    expect((screen.getByTestId('ms-field') as HTMLInputElement).value).toBe('a fragile keystroke');

    // Return to the manuscript → visible again, value preserved.
    fireEvent.click(screen.getByTestId('bp-galley-tab-manuscript'));
    expect(screen.getByTestId('bp-galley-doc-manuscript')).not.toHaveAttribute('hidden');
    expect((screen.getByTestId('ms-field') as HTMLInputElement).value).toBe('a fragile keystroke');
  });
});

// ---------------------------------------------------------------------------
// GW3 Phase 4 — find bar wiring (debounce, replace-notice honesty).
// ---------------------------------------------------------------------------

const COUNT = (over: Partial<SearchCount> = {}): SearchCount => ({
  current: 1,
  total: 2,
  capped: false,
  ...over,
});

/** Render the pane on the manuscript with a MOCK manuscript search handle and open the bar. */
function searchHarness(handleOver: Partial<ManuscriptSearchHandle> = {}) {
  const ref = createRef<GalleyPaneHandle>();
  const handle: ManuscriptSearchHandle = {
    setQuery: vi.fn(() => COUNT()),
    next: vi.fn(() => COUNT({ current: 2 })),
    prev: vi.fn(() => COUNT()),
    replaceCurrent: vi.fn(() => COUNT()),
    replaceAll: vi.fn(async () => ({ ok: true, replaced: 2 })),
    clear: vi.fn(),
    ...handleOver,
  };
  function H() {
    const [activeDoc, setActiveDoc] = useState<GalleyDoc>('manuscript');
    return (
      <GalleyPane
        ref={ref}
        projectId="p1"
        activeDoc={activeDoc}
        onActiveDocChange={setActiveDoc}
        review={null}
        reviewLoading={false}
        reviewError={null}
        reviewRetry={() => {}}
        flushEditor={vi.fn(() => Promise.resolve(true))}
        getManuscriptSearch={() => handle}
        conceptEditorRef={createRef<ConceptDocEditorHandle>()}
      >
        <div data-testid="ms-subtree" />
      </GalleyPane>
    );
  }
  render(<H />);
  act(() => ref.current!.openSearch());
  return { ref, handle };
}

describe('GalleyPane — find bar (GW3 Phase 4)', () => {
  it('L: debounces the query scan (~200ms) while keeping the input responsive', () => {
    vi.useFakeTimers();
    try {
      const { handle } = searchHarness();
      const input = screen.getByTestId('bp-search-input');
      fireEvent.change(input, { target: { value: 'c' } });
      fireEvent.change(input, { target: { value: 'ca' } });
      fireEvent.change(input, { target: { value: 'cat' } });
      // Input value is immediate (controlled); the scan is still pending.
      expect(input).toHaveValue('cat');
      expect(handle.setQuery).not.toHaveBeenCalled();
      act(() => {
        vi.advanceTimersByTime(200);
      });
      // A single scan for the final value — not one per keystroke.
      expect(handle.setQuery).toHaveBeenCalledTimes(1);
      expect(handle.setQuery).toHaveBeenCalledWith('cat', { caseSensitive: false, wholeWord: false });
    } finally {
      vi.useRealTimers();
    }
  });

  it('L: Enter flushes the pending scan BEFORE stepping (acts on the fresh query)', () => {
    vi.useFakeTimers();
    try {
      const { handle } = searchHarness();
      const input = screen.getByTestId('bp-search-input');
      fireEvent.change(input, { target: { value: 'cat' } });
      // Enter before the debounce elapses.
      fireEvent.keyDown(input, { key: 'Enter' });
      expect(handle.setQuery).toHaveBeenCalledWith('cat', { caseSensitive: false, wholeWord: false });
      expect(handle.next).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('I2: a manuscript persistWarning surfaces as a notice, never a rollback message', async () => {
    searchHarness({
      replaceAll: vi.fn(async () => ({ ok: true, replaced: 2, persistWarning: 'kept locally until it saves' })),
    });
    const input = screen.getByTestId('bp-search-input');
    fireEvent.change(input, { target: { value: 'cat' } });
    // Wait out the debounce so the tally lands and Replace all enables.
    await screen.findByTestId('bp-search-tally');
    await act(async () => {
      fireEvent.click(screen.getByTestId('bp-search-replace-all'));
    });
    const notice = await screen.findByTestId('bp-search-notice');
    expect(notice).toHaveTextContent('kept locally until it saves');
  });

  it('I1: a manuscript replace failure surfaces the error notice', async () => {
    searchHarness({
      replaceAll: vi.fn(async () => ({ ok: false, error: "Couldn't save your latest changes before replacing — nothing was changed." })),
    });
    const input = screen.getByTestId('bp-search-input');
    fireEvent.change(input, { target: { value: 'cat' } });
    await screen.findByTestId('bp-search-tally');
    await act(async () => {
      fireEvent.click(screen.getByTestId('bp-search-replace-all'));
    });
    const notice = await screen.findByTestId('bp-search-notice');
    expect(notice).toHaveTextContent('nothing was changed');
  });

  it('K3: re-applies the query in the background when async read-only content lands', async () => {
    const ref = createRef<GalleyPaneHandle>();
    function H() {
      const [activeDoc, setActiveDoc] = useState<GalleyDoc>('manuscript');
      return (
        <GalleyPane
          ref={ref}
          projectId="p1"
          activeDoc={activeDoc}
          onActiveDocChange={setActiveDoc}
          review={null}
          reviewLoading={false}
          reviewError={null}
          reviewRetry={() => {}}
          flushEditor={vi.fn(() => Promise.resolve(true))}
          getManuscriptSearch={() => null}
          conceptEditorRef={createRef<ConceptDocEditorHandle>()}
        >
          <div data-testid="ms-subtree" />
        </GalleyPane>
      );
    }
    render(<H />);
    act(() => ref.current!.switchTo('canon'));
    await screen.findByTestId('bp-canon-empty');
    act(() => ref.current!.openSearch());

    // Search a unique token the empty canon panel does NOT contain yet.
    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'zqxwv' } });
    // After the query debounce: 0 matches over the (still-empty) panel.
    await screen.findByTestId('bp-search-nomatch');

    // Async content lands in the read-only panel (a fetch resolving late).
    const panel = screen.getByTestId('bp-galley-doc-canon');
    act(() => {
      const p = document.createElement('p');
      p.textContent = 'zqxwv';
      panel.appendChild(p);
    });

    // The background re-apply (MutationObserver) heals the count without a
    // manual re-type — the tally now shows the match.
    const tally = await screen.findByTestId('bp-search-tally');
    expect(tally).toHaveTextContent('1 of 1');
  });
});

// ---------------------------------------------------------------------------
// GW3.3 — the concept editor swap: the galley now MOUNTS a ConceptDocEditor and
// drives its symmetric flush + search THROUGH the injected handle (not the
// retired ConceptGalleyDoc sync API). The snapshot-first replace-all itself is
// core-owned (golden DocEditor/ManuscriptEditor suites cover it); what's under
// test here is that the galley DELEGATES to the handle.
// ---------------------------------------------------------------------------

/** A spy DocSearchHandle for overriding a mounted concept editor's `.search`. */
function spySearch(over: Partial<DocSearchHandle> = {}): DocSearchHandle {
  return {
    setQuery: vi.fn(() => COUNT()),
    next: vi.fn(() => COUNT()),
    prev: vi.fn(() => COUNT()),
    replaceCurrent: vi.fn(() => COUNT()),
    replaceAll: vi.fn(async () => ({ ok: true, replaced: 0 })),
    clear: vi.fn(),
    ...over,
  };
}

/** Render controlled, with a real concept editor whose handle tests override to
 *  prove delegation. Returns the refs + the manuscript flush spy. */
function conceptDelegationHarness() {
  const conceptEditorRef = createRef<ConceptDocEditorHandle>();
  const galleyRef = createRef<GalleyPaneHandle>();
  const flushEditor = vi.fn(() => Promise.resolve(true));
  function H() {
    const [activeDoc, setActiveDoc] = useState<GalleyDoc>('manuscript');
    return (
      <GalleyPane
        ref={galleyRef}
        projectId="p1"
        activeDoc={activeDoc}
        onActiveDocChange={setActiveDoc}
        review={null}
        reviewLoading={false}
        reviewError={null}
        reviewRetry={() => {}}
        flushEditor={flushEditor}
        getManuscriptSearch={() => null}
        conceptEditorRef={conceptEditorRef}
      >
        <div data-testid="ms-subtree" />
      </GalleyPane>
    );
  }
  render(<H />);
  return { conceptEditorRef, galleyRef, flushEditor };
}

describe('GalleyPane — concept editor delegation (GW3.3 swap)', () => {
  it('flushes the CONCEPT via its handle on leaving it, not the manuscript flushEditor (symmetric §5.4)', async () => {
    const { conceptEditorRef, galleyRef, flushEditor } = conceptDelegationHarness();
    act(() => galleyRef.current!.switchTo('concept')); // mounts the concept editor
    await screen.findByTestId('bp-concept-editor-slot');
    await waitFor(() => expect(conceptEditorRef.current).toBeTruthy());
    flushEditor.mockClear(); // the manuscript flush already fired on the way in

    const flushSpy = vi.fn(() => Promise.resolve(true));
    conceptEditorRef.current!.flush = flushSpy;
    act(() => galleyRef.current!.switchTo('canon')); // leaving the concept

    expect(flushSpy).toHaveBeenCalledTimes(1);
    // Leaving the concept must NOT re-fire the manuscript flush.
    expect(flushEditor).not.toHaveBeenCalled();
  });

  it('concept replace-all DELEGATES to the editor handle and surfaces its outcome (error on {ok:false})', async () => {
    const { conceptEditorRef, galleyRef } = conceptDelegationHarness();
    act(() => galleyRef.current!.switchTo('concept'));
    await screen.findByTestId('bp-concept-editor-slot');
    await waitFor(() => expect(conceptEditorRef.current).toBeTruthy());

    const replaceAll = vi.fn(async () => ({ ok: false as const, error: 'boom concept replace' }));
    conceptEditorRef.current!.search = spySearch({ replaceAll });

    act(() => galleyRef.current!.openSearch());
    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'cat' } });
    await screen.findByTestId('bp-search-tally');
    await act(async () => {
      fireEvent.click(screen.getByTestId('bp-search-replace-all'));
    });

    // The galley called THROUGH the handle (delegation), and surfaced its error.
    expect(replaceAll).toHaveBeenCalledTimes(1);
    const notice = await screen.findByTestId('bp-search-notice');
    expect(notice).toHaveTextContent('boom concept replace');
  });

  it('surfaces a concept replace-all persistWarning as a notice, never a rollback message', async () => {
    const { conceptEditorRef, galleyRef } = conceptDelegationHarness();
    act(() => galleyRef.current!.switchTo('concept'));
    await screen.findByTestId('bp-concept-editor-slot');
    await waitFor(() => expect(conceptEditorRef.current).toBeTruthy());

    conceptEditorRef.current!.search = spySearch({
      replaceAll: vi.fn(async () => ({ ok: true, replaced: 2, persistWarning: 'kept locally until it saves' })),
    });

    act(() => galleyRef.current!.openSearch());
    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'cat' } });
    await screen.findByTestId('bp-search-tally');
    await act(async () => {
      fireEvent.click(screen.getByTestId('bp-search-replace-all'));
    });

    const notice = await screen.findByTestId('bp-search-notice');
    expect(notice).toHaveTextContent('kept locally until it saves');
  });

  it('a doc switch with search open clears the concept engine via handle.search.clear()', async () => {
    const { conceptEditorRef, galleyRef } = conceptDelegationHarness();
    act(() => galleyRef.current!.switchTo('concept'));
    await screen.findByTestId('bp-concept-editor-slot');
    await waitFor(() => expect(conceptEditorRef.current).toBeTruthy());

    const clear = vi.fn();
    conceptEditorRef.current!.search = spySearch({ clear });

    act(() => galleyRef.current!.openSearch());
    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'cat' } });
    // Switch away with the bar open → the defensive per-engine clear fires.
    act(() => galleyRef.current!.switchTo('canon'));

    await waitFor(() => expect(clear).toHaveBeenCalled());
  });

  it('X2: a first concept visit with search already open shows counts once it loads', async () => {
    // A concept whose one block holds TWO matches for the open query. Uses the
    // REAL editor (no handle override) so the whole plugin path is exercised.
    getConcept.mockResolvedValue({
      ...EMPTY_CONCEPT,
      blocks: [{ id: 'c1', type: 'paragraph', text: 'the cat sat by the other cat', origin: 'writer' }],
    });
    const conceptEditorRef = createRef<ConceptDocEditorHandle>();
    const galleyRef = createRef<GalleyPaneHandle>();
    function H() {
      const [activeDoc, setActiveDoc] = useState<GalleyDoc>('manuscript');
      return (
        <GalleyPane
          ref={galleyRef}
          projectId="p1"
          activeDoc={activeDoc}
          onActiveDocChange={setActiveDoc}
          review={null}
          reviewLoading={false}
          reviewError={null}
          reviewRetry={() => {}}
          flushEditor={vi.fn(() => Promise.resolve(true))}
          getManuscriptSearch={() => null}
          conceptEditorRef={conceptEditorRef}
        >
          <div data-testid="ms-subtree" />
        </GalleyPane>
      );
    }
    render(<H />);
    // Open the bar + type a query while still on the manuscript (no matches yet).
    act(() => galleyRef.current!.openSearch());
    fireEvent.change(screen.getByTestId('bp-search-input'), { target: { value: 'cat' } });
    // FIRST visit to the Concept — the editor mounts THIS commit.
    act(() => galleyRef.current!.switchTo('concept'));

    // Once the concept loads, the open query re-applies and the tally shows the
    // matches — without a retype. (Regression: it stuck with no tally / 0 of 0.)
    const tally = await screen.findByTestId('bp-search-tally');
    expect(tally).toHaveTextContent(/of 2\b/);
  });
});
