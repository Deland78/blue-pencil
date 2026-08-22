/**
 * gotoCite (GW3 Phase 2, Task 7) — jump the galley to a cited fragment.
 *
 * A citation chip in the transcript names a doc + a ref id (a manuscript block
 * id, or a galley `data-pid`). Clicking it flips the galley to that doc and
 * scrolls the fragment into view with a brief, colorblind-safe flash.
 *
 * ORDER IS LOAD-BEARING: the galley's active doc is CONTROLLED by WorkspacePage,
 * and TipTap's position/scroll APIs throw against a display:none subtree — so the
 * flip MUST commit to the DOM (via flushSync in the caller-supplied setActiveDoc
 * path) BEFORE any scroll runs. `runGotoCite` therefore flips first, then scrolls;
 * tests assert that order by spying setActiveDoc and the scroll fn.
 *
 * Flash discipline (the writer is red-green colourblind): the pulse is a
 * LIGHTNESS + outline ring (blue-ink), never a red/green fill — meaning rides on
 * motion + a ring, not hue. Retriggered by removing→reflow→re-adding the class,
 * the QuoteTray `bp-qchip-flash` idiom, so a repeat jump replays it.
 */
import { flushSync } from 'react-dom';
import { DOC_LABELS, type GalleyDoc } from './docLabels';

/** The brief highlight class applied to a jumped-to fragment. */
export const CITE_FLASH_CLASS = 'bp-cite-flash';
/** How long the flash lingers before it is peeled back off the target (ms). */
const FLASH_MS = 1100;

/** The known galley doc keys — a citation to anything else is ignored (no throw). */
const KNOWN_DOCS = new Set<string>(Object.keys(DOC_LABELS));

/**
 * Escape a value for a CSS attribute selector (CSS.escape where available). The
 * ONE copy — `ManuscriptEditor` imports this rather than keeping its own.
 */
export function cssEscape(value: string): string {
  const g = globalThis as { CSS?: { escape?: (s: string) => string } };
  if (g.CSS && typeof g.CSS.escape === 'function') return g.CSS.escape(value);
  // Minimal fallback: quote-break characters that would derail an attr selector.
  return value.replace(/["\\\]]/g, '\\$&');
}

/**
 * Apply the flash class to `el`, retriggering the CSS animation even if the
 * class is already present (remove → force reflow → re-add), then peel it off
 * once the animation has run so a later jump can replay it cleanly.
 */
export function flashElement(el: HTMLElement): void {
  el.classList.remove(CITE_FLASH_CLASS);
  // Force a reflow so the browser treats the re-add as a fresh animation start.
  void el.offsetWidth;
  el.classList.add(CITE_FLASH_CLASS);
  window.setTimeout(() => el.classList.remove(CITE_FLASH_CLASS), FLASH_MS);
}

/**
 * Scroll to a read-only galley doc's fragment (`[data-doc][data-pid]`) and flash
 * it. Returns the element it found (or null) so callers/tests can assert the hit.
 */
export function scrollGalleyRef(doc: string, refId: string): HTMLElement | null {
  const el = document.querySelector<HTMLElement>(
    `[data-doc="${cssEscape(doc)}"][data-pid="${cssEscape(refId)}"]`,
  );
  if (el) {
    el.scrollIntoView({ block: 'center' });
    flashElement(el);
  }
  return el;
}

/** Default poll cadence + ceiling for waiting on a jumped-to target to mount. */
const POLL_INTERVAL_MS = 50;
const POLL_TIMEOUT_MS = 2000;

/** The wiring `runGotoCite` needs from WorkspacePage (all injectable for tests). */
export interface GotoCiteDeps {
  /**
   * Flip the galley's controlled active doc. Routed through GalleyPane's own
   * `switchTo` so the flip MARKS THE DOC VISITED (lazy-mount semantics hold) and
   * flushes the editor when leaving the manuscript. WorkspacePage wraps it in
   * flushSync so the tab is on-screen (not display:none) before any scroll.
   */
  setActiveDoc: (doc: GalleyDoc) => void;
  /** Scroll + flash a manuscript block by id; returns TRUE once the block exists. */
  scrollManuscriptBlock: (blockId: string) => boolean;
  /** Override the read-only-doc scroll (defaults to `scrollGalleyRef`). */
  scrollGalley?: (doc: string, refId: string) => HTMLElement | null;
  /**
   * A DEFINITIVE miss: the target never appeared within the timeout (a stale
   * letter-pid from an older review, or a block cut from the current draft).
   * WorkspacePage surfaces a quiet inline notice; never a silent no-op.
   */
  onMiss?: (doc: string) => void;
  /** Poll cadence override (tests keep it tiny for determinism). */
  pollIntervalMs?: number;
  /** Poll ceiling override (tests keep it tiny for determinism). */
  pollTimeoutMs?: number;
}

/**
 * Poll `attempt` (which returns true once it has hit + scrolled its target) on
 * an interval up to `timeout`. Tries once immediately (the common case: the doc
 * is already mounted), then waits — a never-visited read-only doc fetches its
 * content async, so its `[data-pid]` node only appears a frame or two later.
 * Resolves true on a hit, false on timeout.
 */
function pollForTarget(
  attempt: () => boolean,
  intervalMs: number,
  timeoutMs: number,
): Promise<boolean> {
  if (attempt()) return Promise.resolve(true);
  return new Promise((resolve) => {
    const start = Date.now();
    const tick = () => {
      if (attempt()) {
        resolve(true);
        return;
      }
      if (Date.now() - start >= timeoutMs) {
        resolve(false);
        return;
      }
      setTimeout(tick, intervalMs);
    };
    setTimeout(tick, intervalMs);
  });
}

/**
 * Jump the galley to a cited fragment: flip to its doc FIRST (synchronously, so
 * the tab is on-screen before any scroll), THEN wait for the target to exist and
 * scroll + flash it. The flip stays synchronous (flushSync in setActiveDoc); only
 * the SCROLL waits — a never-visited read-only doc mounts on the flip but fetches
 * its body async, so the `[data-pid]`/`[data-block-id]` node can land a beat
 * later. On a definitive miss (timeout) `onMiss(doc)` fires so the caller can
 * show a quiet notice. Unknown docs are ignored rather than throwing. Returns a
 * promise that resolves once the target is hit OR the wait times out.
 */
export function runGotoCite(doc: string, refId: string, deps: GotoCiteDeps): Promise<void> {
  if (!KNOWN_DOCS.has(doc)) return Promise.resolve();
  // 'continuity' is no longer a navigable galley tab (UAT #11). Route any stray
  // continuity citation to Canon (as ContinuitySlip already does) so the tab strip
  // never lands on an off-strip doc — which would leave NO tab selected and no
  // roving-tabindex entry point. The continuity ref won't match under Canon, so the
  // scroll simply misses and the quiet onMiss notice fires.
  const resolvedDoc = doc === 'continuity' ? 'canon' : doc;
  const galleyDoc = resolvedDoc as GalleyDoc;
  // Commit the tab flip to the DOM BEFORE scrolling — flushSync makes the
  // controlled setActiveDoc land synchronously (the restore path's invariant).
  flushSync(() => deps.setActiveDoc(galleyDoc));
  // `attempt` both TESTS existence and, on a hit, scrolls + flashes (once).
  const attempt =
    galleyDoc === 'manuscript'
      ? () => deps.scrollManuscriptBlock(refId)
      : () => (deps.scrollGalley ?? scrollGalleyRef)(resolvedDoc, refId) !== null;
  return pollForTarget(
    attempt,
    deps.pollIntervalMs ?? POLL_INTERVAL_MS,
    deps.pollTimeoutMs ?? POLL_TIMEOUT_MS,
  ).then((hit) => {
    if (!hit) deps.onMiss?.(resolvedDoc);
  });
}
