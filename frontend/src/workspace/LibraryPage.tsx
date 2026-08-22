/**
 * LibraryPage (Phase 1, Task 6) — the Blue Pencil shell's front door.
 *
 * Replaces the legacy Dashboard at `/`. Lists projects on the ink desk;
 * each card routes by `story_type`: short-form (short story / flash fiction)
 * opens the writer-holds-the-pen workspace at `/write/:id`, everything else
 * keeps the legacy chapter view at `/projects/:id`.
 *
 * Ships the standing-rule states: loading (skeleton cards), error (plain words
 * + retry), and empty (a single "Start a project" button that creates a scratch
 * draft and drops the writer straight into the workspace). Every "New project"
 * affordance is a create-and-go button — the legacy new-project form is gone.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  listProjects, createProject, exportStory, importStory,
  ManuscriptApiError, type ProjectMeta,
} from './api';
import { projectHref, formLabel, cardMetaLabel, sortProjectsByRecency } from './projectFormat';
import { APP_VERSION } from '../version';
import './theme.css';

type Status = 'loading' | 'error' | 'ready';

/** How long a toast lingers before auto-dismissing (parity with DocEditor). */
const TOAST_MS = 6000;

/** Human-readable copy for any thrown error, never a raw HTTP string. */
function errorText(err: unknown): string {
  if (err instanceof ManuscriptApiError) return err.detail ?? err.message;
  if (err instanceof Error) return err.message;
  return 'Something went wrong. Please try again.';
}

/**
 * Import-specific error copy. A 422 carries a readable `detail` (bad file /
 * format / size) — show it. A plain Error is our own "not valid JSON" guard —
 * show its message. Anything else (500 / network drop / timeout) is a distinct
 * generic-failure line so the writer knows to just retry (spec §6.5).
 */
function importErrorText(err: unknown): string {
  if (err instanceof ManuscriptApiError) {
    return err.detail ?? 'Import failed — try again.';
  }
  if (err instanceof Error && err.message) return err.message;
  return 'Import failed — try again.';
}

export function LibraryPage() {
  const navigate = useNavigate();
  const [status, setStatus] = useState<Status>('loading');
  const [projects, setProjects] = useState<ProjectMeta[]>([]);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  // Bumping this re-runs the fetch effect; retry drives it from an event handler.
  const [reloadKey, setReloadKey] = useState(0);

  // The empty-state "start a fresh draft" scratch-project create is a fire-from-
  // an-event async: it needs its own in-flight + error state, and an unmounted
  // guard so a slow create resolving after navigation never touches dead state.
  const [creatingDraft, setCreatingDraft] = useState(false);
  const [draftError, setDraftError] = useState<string | null>(null);
  // Which create affordance failed, so the error slip renders at THAT button only
  // — the header, grid, and empty slips all read the shared draftError, so without
  // this a single failure would show (and announce, role="alert") in two places.
  const [draftErrorAt, setDraftErrorAt] = useState<'header' | 'grid' | 'empty' | null>(null);
  const unmountedRef = useRef(false);
  const draftInFlightRef = useRef(false);

  // Export/import (GW 3.7 PR2): a single bottom toast reports the outcome, and
  // the hidden file input backs the top-level "Import story" button.
  const [toast, setToast] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    unmountedRef.current = false;
    return () => { unmountedRef.current = true; };
  }, []);

  // Auto-dismiss the toast.
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), TOAST_MS);
    return () => clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const list = await listProjects();
        if (!active) return;
        setProjects(list);
        setErrorDetail(null);
        setStatus('ready');
      } catch (err) {
        if (!active) return;
        setErrorDetail(errorText(err));
        setStatus('error');
      }
    })();
    return () => { active = false; };
  }, [reloadKey]);

  const retry = () => {
    setStatus('loading');
    setErrorDetail(null);
    setReloadKey((k) => k + 1);
  };

  // FDD §2.1: the empty state's secondary action creates a scratch short_story
  // project and drops the writer straight into the workspace desk.
  const openFreshDraft = useCallback(async (origin: 'header' | 'grid' | 'empty') => {
    if (draftInFlightRef.current) return;
    draftInFlightRef.current = true;
    setCreatingDraft(true);
    setDraftError(null);
    setDraftErrorAt(null);
    try {
      const project = await createProject({
        title: 'Untitled draft',
        genre: ['fiction'],
        target_audience: 'adult',
        description: 'Started from a fresh draft.',
        story_type: 'short_story',
        total_word_count_min: 1000,
        total_word_count_max: 15000,
      });
      if (unmountedRef.current) return;
      // Navigate away on success — leave creatingDraft true so the button can't
      // re-fire during the route transition.
      navigate(`/write/${project.id}`);
    } catch (err) {
      if (unmountedRef.current) return;
      setDraftError(errorText(err));
      setDraftErrorAt(origin);
      setCreatingDraft(false);
      draftInFlightRef.current = false;
    }
  }, [navigate]);

  // Export a single story to a `.gwstory` download; a failure (e.g. 404) toasts.
  const onExport = useCallback(async (project: ProjectMeta) => {
    try {
      await exportStory(project.id);
    } catch (err) {
      if (unmountedRef.current) return;
      setToast(errorText(err));
    }
  }, []);

  // Import a `.gwstory` file the writer picks: read → parse → POST → toast the
  // action (version_added / story_created / no_change) or the failure.
  const onImportFile = useCallback(async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    // Clear the input so re-picking the SAME file still fires a change event.
    event.target.value = '';
    if (!file) return;
    setImporting(true);
    setToast(null);
    try {
      const text = await file.text();
      let parsed: unknown;
      try {
        parsed = JSON.parse(text);
      } catch {
        throw new Error("That file isn't a valid .gwstory file.");
      }
      const result = await importStory(parsed);
      if (unmountedRef.current) return;
      if (result.action === 'version_added') {
        setToast(`Imported as v${result.version_number} — open History to review`);
      } else if (result.action === 'story_created') {
        setToast('Story imported');
        setReloadKey((k) => k + 1);   // refresh the Library so it appears
      } else {
        setToast('Already up to date');
      }
    } catch (err) {
      if (unmountedRef.current) return;
      setToast(importErrorText(err));
    } finally {
      if (!unmountedRef.current) setImporting(false);
    }
  }, []);

  return (
    <div className="bp-root">
      <header className="bp-topbar">
        <Link to="/" className="bp-wordmark">
          Ghost&nbsp;Writer <span className="bp-tick">{APP_VERSION}</span>
        </Link>
        <span className="bp-spacer" />
        <Link to="/studio" className="bp-toplink">Config</Link>
      </header>

      <div className="bp-stage">
        <main className="bp-library">
          <div className="bp-lib-wrap">
            <div className="bp-lib-head">
              <div>
                <h1>The desk is yours.<br /><em>The editor is in.</em></h1>
                <div className="bp-sub">
                  You write. It reads closely, argues honestly, and never touches your words without asking.
                </div>
              </div>
              <div className="bp-head-cta">
                <button
                  type="button"
                  className="bp-btn"
                  data-testid="bp-lib-import"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={importing}
                  aria-busy={importing}
                >
                  {importing ? 'Importing…' : 'Import story'}
                </button>
                {/* Hidden picker backing the Import button (no dead control). */}
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".gwstory,application/json"
                  className="bp-visually-hidden"
                  data-testid="bp-lib-import-input"
                  onChange={(e) => void onImportFile(e)}
                />
                <button
                  type="button"
                  className="bp-btn bp-primary"
                  data-testid="bp-lib-new-project"
                  onClick={() => void openFreshDraft('header')}
                  disabled={creatingDraft}
                  aria-busy={creatingDraft}
                >
                  {creatingDraft ? 'Starting…' : '+ New project'}
                </button>
                {draftError && draftErrorAt === 'header' && (
                  <p className="bp-empty-error" role="alert" data-testid="bp-lib-new-project-error">
                    Couldn't start a project: {draftError}
                  </p>
                )}
              </div>
            </div>

            {status === 'loading' && <LibrarySkeleton />}
            {status === 'error' && <LibraryError detail={errorDetail} onRetry={retry} />}
            {status === 'ready' && (
              projects.length === 0
                ? (
                  <LibraryEmpty
                    onStartDraft={() => void openFreshDraft('empty')}
                    creating={creatingDraft}
                    error={draftErrorAt === 'empty' ? draftError : null}
                  />
                )
                : (
                  <>
                    <div className="bp-grid">
                      {/* Most-recently-edited first (GW3.6 slice 4). */}
                      {sortProjectsByRecency(projects).map((project) => (
                        <ProjectCard
                          key={project.id}
                          project={project}
                          onExport={() => void onExport(project)}
                        />
                      ))}
                      <button
                        type="button"
                        className="bp-new"
                        aria-label="New project"
                        data-testid="bp-lib-grid-new"
                        onClick={() => void openFreshDraft('grid')}
                        disabled={creatingDraft}
                        aria-busy={creatingDraft}
                      >
                        <span className="bp-plus">+</span>
                        <small>New project</small>
                      </button>
                    </div>
                    {/* The create error also surfaces here, beside the grid button —
                        the header slip can be scrolled off-screen on a long grid, so
                        without this the bottom '+' would look like a dead control. */}
                    {draftError && draftErrorAt === 'grid' && (
                      <p
                        className="bp-empty-error"
                        role="alert"
                        data-testid="bp-lib-grid-draft-error"
                      >
                        Couldn't start a project: {draftError}
                      </p>
                    )}
                  </>
                )
            )}
          </div>
        </main>
      </div>

      {toast && (
        <div className="bp-toast" role="status" data-testid="bp-lib-toast">
          {toast}
        </div>
      )}
    </div>
  );
}

function ProjectCard({ project, onExport }: { project: ProjectMeta; onExport: () => void }) {
  // Every project opens the manuscript workspace — the legacy chapter view is gone
  // (B2), so there is no second card variant and no dead 'chapters →' control.
  const [menuOpen, setMenuOpen] = useState(false);

  // Close the overflow menu on any outside click (the menu is a sibling of the
  // navigating card Link, so it must not swallow a card open).
  useEffect(() => {
    if (!menuOpen) return;
    const close = () => setMenuOpen(false);
    document.addEventListener('click', close);
    return () => document.removeEventListener('click', close);
  }, [menuOpen]);

  return (
    <div className="bp-card-wrap">
      <Link to={projectHref(project)} className="bp-card bp-writes">
        <div className="bp-form">{formLabel(project.story_type)}</div>
        <h3>{project.title || 'Untitled'}</h3>
        {project.description && <div className="bp-desc">{project.description}</div>}
        <div className="bp-foot">
          <span>{cardMetaLabel(project)}</span>
          <span>open desk →</span>
        </div>
      </Link>
      <div className="bp-card-menu">
        <button
          type="button"
          className="bp-card-menu-btn"
          aria-label="Story actions"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          data-testid={`bp-card-menu-${project.id}`}
          onClick={(e) => { e.stopPropagation(); setMenuOpen((o) => !o); }}
        >
          ⋯
        </button>
        {menuOpen && (
          <div className="bp-menu-pop" role="menu">
            <button
              type="button"
              role="menuitem"
              className="bp-menu-item"
              data-testid={`bp-card-export-${project.id}`}
              onClick={(e) => { e.stopPropagation(); setMenuOpen(false); onExport(); }}
            >
              Export story
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function LibrarySkeleton() {
  return (
    <div className="bp-grid" data-testid="bp-lib-skeleton" aria-hidden="true">
      {[0, 1, 2, 3, 4, 5].map((i) => (
        <div className="bp-skel" key={i}>
          <div className="bp-skel-line bp-w-40" />
          <div className="bp-skel-line bp-w-80" />
          <div className="bp-skel-line bp-w-60" />
        </div>
      ))}
    </div>
  );
}

function LibraryEmpty({
  onStartDraft,
  creating,
  error,
}: {
  onStartDraft: () => void;
  creating: boolean;
  error: string | null;
}) {
  return (
    <div className="bp-empty">
      <div className="bp-empty-mark">✎</div>
      <h2>A clean desk</h2>
      <p>No projects yet. Start one and the editor will take the chair across from you.</p>
      <button
        type="button"
        className="bp-btn bp-primary"
        data-testid="bp-lib-empty-draft"
        onClick={onStartDraft}
        disabled={creating}
        aria-busy={creating}
      >
        {creating ? 'Starting a project…' : 'Start a project'}
      </button>
      {error && (
        <p className="bp-empty-error" data-testid="bp-lib-empty-draft-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function LibraryError({ detail, onRetry }: { detail: string | null; onRetry: () => void }) {
  return (
    <div className="bp-error" role="alert">
      <div className="bp-error-mark">!</div>
      <h2>The library didn't load</h2>
      <p>We couldn't reach your projects. Check that the writing service is running, then try again.</p>
      {detail && <div className="bp-detail">{detail}</div>}
      <button type="button" className="bp-btn" onClick={onRetry}>Try again</button>
    </div>
  );
}
