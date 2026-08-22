/**
 * Shared galley-document identity + labels (GW3 Phase 1, post-review Group K).
 *
 * ONE source of truth for the galley docs and their human labels, so the
 * GalleyPane tab strip and any quote/citation UI can't drift apart.
 *
 * NOTE for the table wave: `table/quotes.ts` still keeps its own private
 * `DOC_LABELS` copy (that file is owned by another wave this round). It should
 * import `DOC_LABELS` / `docLabel` from here and delete its copy — this module
 * lives outside `table/` precisely so that import is a one-liner with no
 * dependency cycle.
 */

/** The documents that share the galley's one paper surface. */
export type GalleyDoc = 'manuscript' | 'outline' | 'concept' | 'letter' | 'continuity' | 'canon';

/** Human labels for the galley docs; the tab strip + citation chips share these. */
export const DOC_LABELS: Readonly<Record<GalleyDoc, string>> = {
  manuscript: 'Manuscript',
  outline: 'Outline',
  concept: 'Concept',
  letter: "Editor's Letter",
  continuity: 'Continuity',
  canon: 'Canon',
};

/** Display label for a source-doc key; unknown keys fall back to Capitalized. */
export function docLabel(doc: string): string {
  return (DOC_LABELS as Record<string, string>)[doc] ?? doc.charAt(0).toUpperCase() + doc.slice(1);
}
