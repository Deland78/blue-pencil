/**
 * Desk audit — GW3 Phase 1, Task 8 (roadmap DM5: "No dead controls: every
 * rendered affordance in the new shell acts; retired rails are gone, not
 * stubbed").
 *
 * Three static sweeps in the repo's route-audit style (import.meta.glob raw
 * sources + the reachable-import graph from App.tsx's route table):
 *
 *  1. RETIREMENT — no module reachable from any route references the retired
 *     rail surfaces (ReviewRail, CanonRail, StoryRail, JazzRail, JazzRoom,
 *     VoiceRail), and their files are deleted, not stubbed. (WorkspacePage's
 *     own import audit covers workspace/**; this walks the WHOLE app graph.)
 *
 *  2. DEAD CONTROLS — every `<button …>` tag in the new desk shell's sources
 *     (WorkspacePage + galley/* + table/*) carries an onClick handler in its
 *     opening tag, or is an explicit form-submit wired to a form onSubmit in
 *     the same file. A rendered button with neither is a dead control.
 *     (Behavioral coverage of what the handlers DO lives in the per-component
 *     tests; this sweep guarantees no affordance ships with no wiring at all.)
 *
 *  3. STATES — each of the five galley documents and the table pane ships an
 *     empty state (and the async ones their loading/error branches): asserted
 *     as source markers here, behaviorally in the per-doc tests.
 */
import { describe, it, expect } from 'vitest';
import { verbsFor, CURRENT_PHASE } from '../table/verbs';

const RAW_REL = import.meta.glob('../../**/*.{ts,tsx}', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>;

// Vite keys the glob RELATIVE TO THIS FILE ('./x' | '../x' | '../../x'), so
// files under src/workspace collapse to '../…'. Canonicalize everything to
// src-rooted paths ('src/…') before doing graph work.
const HERE = ['src', 'workspace', '__tests__'];
function canon(fromDir: string[], rel: string): string {
  const stack = [...fromDir];
  for (const part of rel.split('/')) {
    if (part === '' || part === '.') continue;
    else if (part === '..') stack.pop();
    else stack.push(part);
  }
  return stack.join('/');
}
const RAW: Record<string, string> = Object.fromEntries(
  Object.entries(RAW_REL).map(([k, v]) => [canon(HERE, k), v]),
);

const APP_KEY = 'src/App.tsx';

function resolveKey(fromKey: string, spec: string): string | null {
  const base = canon(fromKey.split('/').slice(0, -1), spec);
  const candidates = [base, `${base}.tsx`, `${base}.ts`, `${base}/index.tsx`, `${base}/index.ts`];
  return candidates.find((c) => c in RAW) ?? null;
}

function reachableFromRoutes(): Map<string, string> {
  const seen = new Map<string, string>();
  const queue: string[] = [APP_KEY];
  // Static imports, plus `import('./x')` — lazily loaded screens are routes too.
  const importRe = /(?:from\s+|import\s+|import\()['"](\.[^'"]+)['"]/g;
  while (queue.length) {
    const key = queue.shift()!;
    if (seen.has(key)) continue;
    const src = RAW[key];
    if (src === undefined) continue;
    seen.set(key, src);
    for (const match of src.matchAll(importRe)) {
      const resolved = resolveKey(key, match[1]);
      if (resolved && !seen.has(resolved)) queue.push(resolved);
    }
  }
  return seen;
}

const RETIRED_RAILS = [
  'ReviewRail',
  'CanonRail',
  'StoryRail',
  'JazzRail',
  'JazzRoom',
  'VoiceRail',
] as const;

/** The new desk shell's sources (test files excluded). */
const SHELL_KEYS = Object.keys(RAW).filter(
  (k) =>
    !/\.test\.tsx?$/.test(k) &&
    (k === 'src/workspace/WorkspacePage.tsx' ||
      /workspace\/galley\/[^/]+\.tsx$/.test(k) ||
      /workspace\/table\/[^/]+\.tsx$/.test(k)),
);

describe('desk audit (GW3 P1 DM5)', () => {
  const reachable = reachableFromRoutes();
  const entries = [...reachable.entries()];

  it('walker sanity: the desk shell is route-reachable', () => {
    const keys = entries.map(([k]) => k);
    expect(keys).toContain('src/workspace/WorkspacePage.tsx');
    expect(keys).toContain('src/workspace/galley/GalleyPane.tsx');
    expect(keys).toContain('src/workspace/galley/OutlineEditor.tsx');
    expect(keys).toContain('src/studio/StudioPage.tsx');
    expect(keys).toContain('src/workspace/table/TablePane.tsx');
    // And the shell file list below actually found files (no vacuous pass).
    expect(SHELL_KEYS.length).toBeGreaterThanOrEqual(10);
  });

  it('retired rails are deleted and unreferenced from any route', () => {
    // Strip comments first: a prose mention ("the ReviewRail that used to…")
    // is history, not a reference — only CODE identifiers count.
    const decomment = (src: string) =>
      src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    for (const rail of RETIRED_RAILS) {
      // Files gone (deleted, not stubbed):
      expect(`src/workspace/${rail}.tsx` in RAW, `${rail}.tsx should be deleted`).toBe(false);
      // No route-reachable module references the component identifier in code:
      const offenders = entries
        .filter(([k]) => !/\.test\.tsx?$/.test(k))
        .filter(([, src]) => new RegExp(`\\b${rail}\\b`).test(decomment(src)))
        .map(([k]) => k);
      expect(offenders, `${rail} referenced by route-reachable modules`).toEqual([]);
    }
  });

  it('every <button> in the desk shell wires a handler (no dead controls)', () => {
    // Extract each <button ...> opening tag (multiline-safe) and require an
    // onClick= inside it, or type="submit" backed by a form onSubmit in the file.
    const offenders: string[] = [];
    for (const key of SHELL_KEYS) {
      const src = RAW[key];
      const tags = src.match(/<button\b[^>]*>/gs) ?? [];
      for (const tag of tags) {
        const wired =
          /onClick\s*=/.test(tag) ||
          (/type\s*=\s*["']submit["']/.test(tag) && /onSubmit\s*=/.test(src));
        if (!wired) offenders.push(`${key}: ${tag.slice(0, 80)}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('all five galley documents + the table pane ship empty states', () => {
    const get = (suffix: string) => {
      const key = Object.keys(RAW).find((k) => k.endsWith(suffix) && !/\.test\./.test(k));
      expect(key, `${suffix} missing`).toBeTruthy();
      return RAW[key!];
    };
    // Assert on the state's data-testid, NOT its copy — so wording edits (the
    // honest empty-state rewrites) never break this structural audit.
    // The manuscript AND concept empty states live in the shared DocEditor core
    // (the Placeholder copy) — the read-only galley docs + table each ship
    // their own empty-state testid:
    expect(get('galley/LetterDoc.tsx')).toMatch(/data-testid="bp-letter-empty"/);
    expect(get('galley/CanonBookDoc.tsx')).toMatch(/data-testid="bp-canon-empty"/);
    // Phase 2 removed the "table is being set" hint; the table's first-run
    // empty state is now its ships-an-empty-state marker.
    expect(get('table/TablePane.tsx')).toMatch(/data-testid="bp-empty-table"/);
    expect(get('table/TablePane.tsx')).not.toMatch(/bp-table-hint/);
    // ManuscriptEditor still ships its own empty/placeholder state:
    expect(get('workspace/ManuscriptEditor.tsx')).toMatch(/placeholder|empty/i);
    // GW3.3: the concept is a DocEditor instance now — its empty/loading/error
    // states live in the core keyed by testidPrefix (bp-concept-editor-slot /
    // -editor-skeleton + the Placeholder), the ManuscriptEditor precedent. The
    // retired ConceptGalleyDoc bp-concept-empty/-loading/-error grid is gone.
    expect(get('workspace/ConceptDocEditor.tsx')).toMatch(/testidPrefix="bp-concept"/);
    // X5: pin the ACTUAL empty-state Placeholder at its real seam —
    // conceptExtensions() in blocks.ts — so dropping the Placeholder fails the
    // audit. (A /placeholder|empty/i grep on the wrapper only matched a docstring.)
    const conceptSchemaSrc = get('workspace/blocks.ts');
    expect(conceptSchemaSrc).toMatch(/conceptExtensions/);
    expect(conceptSchemaSrc).toContain('shape it here, or ask for one at the table.');
    // Async self-fetching docs ship loading + error branches (asserted by testid
    // suffix). The concept + manuscript are DocEditors (core states), not here:
    for (const [f, prefix] of [
      ['galley/LetterDoc.tsx', 'bp-letter'],
      ['galley/CanonBookDoc.tsx', 'bp-canon'],
      ['table/TablePane.tsx', 'bp-table'],
    ] as const) {
      const src = get(f);
      expect(src, `${f} loading state`).toMatch(new RegExp(`data-testid="${prefix}-loading"`));
      expect(src, `${f} error state`).toMatch(new RegExp(`data-testid="${prefix}-error"`));
    }
  });
});

/**
 * Phase-2 sweep (Task 8): the desk's live states — streaming, the in-thread
 * error slip, and the honest connection-lost slip — asserted as SOURCE
 * markers here (same discipline as the empty/loading/error sweep above), with
 * full behavioural coverage living in the per-component tests
 * (ChatTurn.test.tsx's "streaming + interactive citations" block and
 * TablePane.test.tsx's "send + streaming reply" block, which this sweep does
 * not duplicate — it only guarantees the affordances still exist in source).
 */
describe('desk audit — Phase 2 live states (GW3 P2 Task 8)', () => {
  const get = (suffix: string) => {
    const key = Object.keys(RAW).find((k) => k.endsWith(suffix) && !/\.test\./.test(k));
    expect(key, `${suffix} missing`).toBeTruthy();
    return RAW[key!];
  };

  it('a streaming turn renders the handwriting caret; a done/persisted turn does not', () => {
    const chatTurn = get('table/ChatTurn.tsx');
    // The caret only renders inside the `streaming &&` guard in the message body.
    expect(chatTurn).toMatch(/\{streaming &&[\s\S]{0,400}data-testid="bp-caret"/);
    // `isStreaming` is DERIVED as `isLiveRow(turn) && turn.done !== true` — false
    // once a live row is finalized (`done`) and for any persisted TableTurn
    // (which has no `done` flag) — so the caret guard above can't fire for either.
    expect(chatTurn).toMatch(/isLiveRow\(turn\) && turn\.done !== true/);
  });

  it('TablePane renders an in-thread error slip with a Retry control on a failed stream', () => {
    const pane = get('table/TablePane.tsx');
    expect(pane).toMatch(/data-testid="bp-table-slip"/);
    // The slip renders on failed OR connectionLost — the failed branch (not the
    // connectionLost ternary arm) is the one that carries the re-submit Retry.
    expect(pane).toMatch(/\(failed \|\| connectionLost\)/);
    expect(pane).toMatch(/The reply didn.t come through\./);
    // The failed-slip Retry re-RUNS the reply for the existing author turn
    // (never re-posts a new author turn) — see retryReply → doReply.
    expect(pane).toMatch(/data-testid="bp-table-slip-retry"[\s\S]{0,60}onClick=\{retryReply\}/);
  });

  it('TablePane renders an honest connection-lost slip (refresh, not re-submit)', () => {
    const pane = get('table/TablePane.tsx');
    expect(pane).toMatch(/connectionLost \?/);
    expect(pane).toMatch(/The connection dropped mid-reply\./);
    // Refresh clears stale live rows + a lost/failed state via the hook reset
    // then rehydrates the durable transcript (refreshTable), never a re-submit.
    expect(pane).toMatch(/onClick=\{refreshTable\}>[\s\S]{0,60}Refresh the table/);
  });
});

/**
 * Verb registry sweep (Task 8, extended to Phase 3): every registered verb
 * renders ONLY where its backing doc/capability exists — proving no verb ever
 * ships as a dead control on a doc (or phase) that can't back it. Runs the
 * real `verbsFor`/`CURRENT_PHASE` (not a source-regex scan) since this is a
 * pure-function registry, not markup — behavioural detail (what a verb's
 * `run` does) stays in verbs.test.ts; this sweep only asserts SCOPE.
 */
describe('desk audit — verb registry (no dead verbs)', () => {
  // Every non-Bring verb, and the doc(s) each is scoped to. Anything NOT in a
  // verb's doc list must never render it.
  const MANUSCRIPT_VERBS = ['why-flagged', 'tighten', 'show-fix', 'continue-here', 'check-canon'] as const;
  const LETTER_VERBS = ['why-note'] as const;
  const CONCEPT_VERBS = ['commit-section'] as const;
  const ALL_SCOPED = [...MANUSCRIPT_VERBS, ...LETTER_VERBS, ...CONCEPT_VERBS] as const;

  it('verbsFor scopes each verb to its backing doc, and Bring is always on', () => {
    const manuscriptIds = verbsFor('manuscript', CURRENT_PHASE).map((v) => v.id);
    expect(manuscriptIds).toEqual(expect.arrayContaining([...MANUSCRIPT_VERBS]));
    for (const id of [...LETTER_VERBS, ...CONCEPT_VERBS]) expect(manuscriptIds).not.toContain(id);

    const letterIds = verbsFor('letter', CURRENT_PHASE).map((v) => v.id);
    expect(letterIds).toEqual(expect.arrayContaining([...LETTER_VERBS]));
    for (const id of [...MANUSCRIPT_VERBS, ...CONCEPT_VERBS]) expect(letterIds).not.toContain(id);

    // The concept offers its own scoped verb (commit-section, GW3.3 §5.6) —
    // never the manuscript/letter verbs.
    const conceptIds = verbsFor('concept', CURRENT_PHASE).map((v) => v.id);
    expect(conceptIds).toEqual(expect.arrayContaining([...CONCEPT_VERBS]));
    for (const id of [...MANUSCRIPT_VERBS, ...LETTER_VERBS]) expect(conceptIds).not.toContain(id);

    // Docs with no ask/structured/commit capability wired: none of the scoped
    // verbs render — only the always-on Bring-to-the-table survives.
    for (const doc of ['canon', 'continuity']) {
      const ids = verbsFor(doc, CURRENT_PHASE).map((v) => v.id);
      for (const verbId of ALL_SCOPED) expect(ids, `${doc} should not offer ${verbId}`).not.toContain(verbId);
      expect(ids).toContain('bring-to-table');
    }

    // The phase-3 structured verbs must NOT render before their minPhase (2).
    const phase2Ids = verbsFor('manuscript', 2).map((v) => v.id);
    for (const verbId of ['show-fix', 'continue-here', 'check-canon']) {
      expect(phase2Ids, `${verbId} must not render at phase 2`).not.toContain(verbId);
    }

    // A phase before every scoped verb's minPhase renders none of them either.
    const prePhaseIds = verbsFor('manuscript', 1).map((v) => v.id);
    for (const verbId of ALL_SCOPED) expect(prePhaseIds).not.toContain(verbId);
    expect(prePhaseIds).toEqual(['bring-to-table']);
  });
});

/**
 * Discuss retirement sweep (Task 8): the old issue-discuss round-trip (a
 * legacy ReviewRail affordance) is retired. This asserts no frontend module
 * still calls a discuss endpoint — a static grep-style check over every
 * source file (not just route-reachable ones), so a caller stashed in a
 * dead-but-still-compiling component would still be caught.
 */
describe('desk audit — discuss retirement (no dangling frontend callers)', () => {
  it('the API client exports no discuss caller, and no source file calls a discuss endpoint', () => {
    const apiKeys = Object.keys(RAW).filter((k) => k.startsWith('src/workspace/api/'));
    expect(apiKeys.length, 'src/workspace/api/ missing').toBeGreaterThan(5);
    const apiSrc = apiKeys.map((k) => RAW[k]).join('\n');
    // No exported function is a discuss caller (`discussIssue`, `discuss`, …).
    expect(apiSrc).not.toMatch(/export (async )?function discuss/i);
    // No literal '/discuss' path segment anywhere in the API client.
    expect(apiSrc).not.toMatch(/['"`][^'"`]*\/discuss(?:['"`/])/);

    // No source file anywhere under src/ (route-reachable or not) references a
    // discuss caller / endpoint literal.
    const offenders = Object.entries(RAW)
      .filter(([k]) => !/\.test\.tsx?$/.test(k))
      .filter(([, src]) => /discussIssue|postDiscuss|['"`][^'"`]*\/discuss(?:['"`/])/.test(src))
      .map(([k]) => k);
    expect(offenders).toEqual([]);
  });
});

/**
 * Phase-3 slip audit (GW3 P3 Task 9): the slips ship EVERY state as a marked,
 * testable surface, and the turn-kind dispatch is exhaustive-with-fallback.
 *
 *  1. SLIP STATES — ProposalSlip's source ships pending / stale / receipt
 *     (applied+declined collapse) / error / revise-input markers; LetterSlip
 *     ships loading / error / empty / delivered; ChatTurn ships the streaming
 *     "drafting…" state. Source markers here, behavior in the co-located tests.
 *  2. NO DEAD CONTROLS — the reopened-receipt and ask-for-a-read affordances
 *     are covered by the button sweep above; the ask-for-a-read control must
 *     also ship its disabled-with-REASON marker (an honest disabled control
 *     names why).
 *  3. KIND DISPATCH — every slip kind ChatTurn routes to <ProposalSlip> is a
 *     member of the api TableTurnKind union, and an UNKNOWN kind falls through
 *     to the prose row (never throws) — asserted behaviorally in
 *     ChatTurn.test.tsx ("unknown kind renders safe fallback"), pinned here at
 *     the source level so the fallthrough branch can't be refactored away.
 */
describe('desk audit — Phase 3 slip states (GW3 P3 Task 9)', () => {
  const SLIP_SRC = RAW['src/workspace/table/ProposalSlip.tsx'];
  const LETTER_SRC = RAW['src/workspace/table/LetterSlip.tsx'];
  const CHATTURN_SRC = RAW['src/workspace/table/ChatTurn.tsx'];
  const TABLEPANE_SRC = RAW['src/workspace/table/TablePane.tsx'];

  it('ProposalSlip ships every decision state as a marked surface', () => {
    // pending (live buttons)
    expect(SLIP_SRC).toMatch(/data-testid="bp-slip"[^>]*data-state="pending"|data-state="pending"/);
    // stale — "the text has moved"
    expect(SLIP_SRC).toMatch(/data-testid="bp-slip-stale"/);
    // decided collapse — the receipt (applied AND declined ride data-state)
    expect(SLIP_SRC).toMatch(/data-testid="bp-slip-receipt"/);
    expect(SLIP_SRC).toMatch(/data-testid="bp-slip-reopen"/);
    // decision failure surface
    expect(SLIP_SRC).toMatch(/data-testid="bp-slip-error"/);
    // revise feedback input + send
    expect(SLIP_SRC).toMatch(/data-testid="bp-slip-revise-input"/);
    expect(SLIP_SRC).toMatch(/data-testid="bp-slip-revise-send"/);
  });

  it('LetterSlip ships loading / error / empty / delivered states', () => {
    expect(LETTER_SRC).toMatch(/data-testid="bp-letter-slip-loading"/);
    expect(LETTER_SRC).toMatch(/data-testid="bp-letter-slip-error"/);
    expect(LETTER_SRC).toMatch(/data-testid="bp-letter-slip-retry"/);
    expect(LETTER_SRC).toMatch(/data-testid="bp-letter-slip-empty"/);
    expect(LETTER_SRC).toMatch(/data-state="delivered"/);
  });

  it('a streaming slip leg shows the honest drafting state', () => {
    expect(CHATTURN_SRC).toMatch(/data-testid="bp-slip-drafting"/);
    // the label is per-kind, read from the ONE slip-kind registry (the shadow
    // DRAFTING_LABEL map was deleted — group M), with a generic fallback.
    expect(CHATTURN_SRC).toMatch(/SLIP_KIND_REGISTRY\[kind[^\]]*\]\?\.draftingLabel \?\? /);
  });

  it('ask-for-a-read is disabled WITH a visible reason, never silently', () => {
    expect(TABLEPANE_SRC).toMatch(/data-testid="bp-table-askread-btn"/);
    expect(TABLEPANE_SRC).toMatch(/bp-table-askread-reason/);
  });

  it('kind dispatch: unknown kinds fall through to the prose row (no throw path)', () => {
    // The slip branch is gated on membership in SLIP_KINDS — an unknown kind
    // (a future phase's, or corrupt data) skips it and renders as prose.
    expect(CHATTURN_SRC).toMatch(/SLIP_KINDS\.has\(kind\)/);
    // The guard defaults a missing kind to 'text' (legacy rows).
    expect(CHATTURN_SRC).toMatch(/turn\.kind \?\? 'text'/);
  });

  it('non-hue redundancy: slip states carry data-state attributes (never hue-only)', () => {
    // Machine-readable state attributes ride the slip roots, so styling keys
    // off state, and tests/tools can audit it without color.
    for (const src of [SLIP_SRC, LETTER_SRC]) {
      expect(src).toMatch(/data-state=/);
    }
  });
});
