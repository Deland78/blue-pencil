/**
 * Route audit (post-deletion, GW3 P6 B2) — the legacy GW2 frontend surface is GONE.
 *
 * This replaces the old App.tsx-graph walker. That walker BFS'd the live import
 * graph from App.tsx and asserted the legacy pitch/concept/act-box modules were
 * unrouted; it also had a "walker sanity check" that REQUIRED those legacy modules
 * to still exist on disk. Both halves are now obsolete: Phase-6 Task B2 deletes the
 * entire legacy surface (src/components, src/pages, src/context, src/hooks,
 * src/utils, src/api.ts, src/types.ts, src/App.css), so the modules the old walker
 * traversed no longer resolve at all.
 *
 * The honest post-deletion signal is a filesystem/RAW-glob existence audit: prove
 * the retired module KEYS no longer resolve, and prove no SURVIVING module imports
 * a retired surface or renders a retired legacy route link. It imports NONE of the
 * deleted modules — it only reads raw source strings via import.meta.glob.
 */
import { describe, it, expect } from 'vitest';

// Raw source of every surviving module under src/, keyed by a path relative to
// THIS file (e.g. '../../api.ts', '../../components/Layout.tsx'). Deleted files
// simply do not appear as keys — that absence is exactly what this audit checks.
const RAW = import.meta.glob('../../**/*.{ts,tsx}', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>;

describe('route audit (post-deletion): legacy GW2 surface removed', () => {
  // Every retired module, keyed relative to this test file. These must no longer
  // resolve — the deletion removed them wholesale, not skipped them.
  const DELETED_KEYS = [
    '../../api.ts',
    '../../types.ts',
    '../../App.css',
    '../../context/AuthContext.tsx',
    '../../pages/CreateProject.tsx',
    '../../pages/ProjectDetail.tsx',
    '../../pages/project/OverviewTab.tsx',
    '../../pages/project/ProjectInfoTab.tsx',
    '../../pages/project/ChapterTab.tsx',
    '../../pages/project/OutlineTab.tsx',
    '../../pages/project/StoryBibleTab.tsx',
    '../../pages/project/types.ts',
    '../../components/ConceptReview.tsx',
    '../../components/ConceptEditor.tsx',
    '../../components/ConceptDiff.tsx',
    '../../components/Layout.tsx',
    '../../components/PendingDeletions.tsx',
    '../../components/ContentActionBar.tsx',
    '../../components/EditableTextArea.tsx',
    '../../components/TokenUsageBar.tsx',
    '../../components/UnsavedChangesDialog.tsx',
    '../../hooks/useEditableContent.ts',
    '../../hooks/useStructuredEditableContent.ts',
    '../../utils/formatters.tsx',
  ];

  it.each(DELETED_KEYS)('%s no longer resolves', (key) => {
    expect(key in RAW).toBe(false);
  });

  it('no surviving module imports a retired legacy surface', () => {
    const importRe =
      /from\s+['"][^'"]*\/(AuthContext|Layout|ConceptReview|ConceptEditor|CreateProject|ProjectDetail|PendingDeletions|ContentActionBar)['"]/;
    const offenders = Object.entries(RAW)
      .filter(([, src]) => importRe.test(src))
      .map(([k]) => k);
    expect(offenders).toEqual([]);
  });

  it('no surviving module renders a retired legacy route link', () => {
    // Literal `to="/projects/new"` etc. Dynamic `to={projectHref(...)}` is not a
    // literal and won't match — surviving cards route via projectHref, which is fine.
    const linkRe = /to=["'](\/projects\/new|\/projects\/:id|\/pending-deletions)["']/;
    const offenders = Object.entries(RAW)
      .filter(([, src]) => linkRe.test(src))
      .map(([k]) => k);
    expect(offenders).toEqual([]);
  });

  it('the wordmark version tick reads the same on every shell surface', () => {
    // The `<span className="bp-tick">X.X</span>` wordmark badge lives in the
    // Library, Workspace and Studio chrome. Version-agnostic: this asserts they
    // AGREE, not any specific number — so it fails on drift (a 3.0 in one shell,
    // 2.0 in the others) without hard-coding the chosen version.
    const tickRe = /className="bp-tick">\s*([^<\s][^<]*?)\s*</;
    const versions = Object.entries(RAW)
      .map(([k, src]) => [k, src.match(tickRe)?.[1]] as const)
      .filter(([, v]) => v !== undefined);
    // sanity: the badge is present on more than one surface (guards a silent rename).
    expect(versions.length).toBeGreaterThan(1);
    const distinct = new Set(versions.map(([, v]) => v));
    expect(distinct.size, `wordmark versions differ: ${JSON.stringify(versions)}`).toBe(1);
  });

  it('every shell wordmark renders {APP_VERSION} imported from src/version.ts', () => {
    const SHELLS = ['WorkspacePage', 'LibraryPage', 'StudioPage'];
    const tickRe = /className="bp-tick">\{APP_VERSION\}</;
    const importRe = /import\s*\{\s*APP_VERSION\s*\}\s*from\s*['"][^'"]*\/version['"]/;
    // Match the shell component files themselves (e.g. '../WorkspacePage.tsx'),
    // not their sibling test files (e.g. 'WorkspacePage.test.tsx' or
    // 'WorkspacePagePullFacts.tsx') — those legitimately have neither the tick
    // markup nor the version import and would otherwise false-positive.
    const offenders = Object.entries(RAW)
      .filter(([k]) => SHELLS.some((s) => k.endsWith(`/${s}.tsx`)))
      .filter(([, src]) => !tickRe.test(src) || !importRe.test(src))
      .map(([k]) => k);
    expect(offenders).toEqual([]);
  });
});
