/**
 * Voice-anchor focus bridge (Phase 5, Task V7).
 *
 * A drift comment in ReviewRail (IssueCard) carries an anchor chip; clicking it
 * must scroll+flash the named approved anchor in the VoiceRail. The two live in
 * different rail sections with no shared parent state, so the chip dispatches a
 * window CustomEvent and the VoiceRail listens — a decoupled bridge (no callback
 * threaded through three components). The rail's approved list is ALWAYS mounted
 * (never hidden behind a toggle), so the listener can scrollIntoView without the
 * hidden-panel no-op that bit the Phase-3 citation scroll.
 *
 * Kept in its own module (not on VoiceRail.tsx) so the component file exports
 * only its component — the react-refresh/only-export-components rule.
 */

/** Fired on window by a drift comment's anchor chip; the Voice rail listens. */
export const VOICE_ANCHOR_FOCUS_EVENT = 'bp:voice-anchor-focus';

/** Ask the Voice rail to scroll+flash an approved anchor by id. */
export function focusVoiceAnchor(anchorId: string): void {
  window.dispatchEvent(
    new CustomEvent(VOICE_ANCHOR_FOCUS_EVENT, { detail: { anchorId } }),
  );
}
