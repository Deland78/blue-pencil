/**
 * Dead-code removal guard (Phase 6, P0 kill list).
 *
 * Pins that the four route-orphaned legacy components deleted in the P0 sweep
 * stay deleted. Each was confirmed to have zero live-route importers before
 * removal (docs/plans/2026-07-05-phase-6-polish.md).
 *
 * A filesystem check (rather than a dynamic `import()`) is used deliberately:
 * Vite statically resolves string-literal `import()` paths at transform time,
 * so a missing module throws during the build step, not as a runtime promise
 * rejection — `existsSync` gives an honest, direct regression signal instead.
 */
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, it, expect } from 'vitest';

const here = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.resolve(here, '..');

const deletedFiles = [
  'pages/CalibrationPage.tsx',
  'components/RulesManager.tsx',
  'components/CalibrationBrowser.tsx',
  'components/ChapterEditor.tsx',
];

describe('dead code removal (Phase 6, P0)', () => {
  it.each(deletedFiles)('%s no longer resolves', (relativePath) => {
    expect(existsSync(path.join(srcDir, relativePath))).toBe(false);
  });
});
