/**
 * Composer (GW3 Phase 2, "The Desk", Task 7).
 *
 * The bottom bar of the table: a persona segmented control, an autosizing
 * textarea, and Send — with the quote tray stacked above (the fragments the
 * writer brought over) and, when the box is empty, a row of idle suggestion
 * chips that seed a real, Phase-2-answerable prompt.
 *
 * Interaction contract:
 *  - Enter sends; Shift+Enter inserts a newline.
 *  - The persona segment (`✎ Editor · ✍ Writer · Both`) sets `addressed` — one
 *    option is always visibly selected (default: Editor). Phase 2 the addressed
 *    persona actually replies (the reply streams into the transcript).
 *  - IDLE SUGGESTION CHIPS render ONLY while the text is empty; clicking one
 *    fills the composer with an honest prompt + its persona. They vanish the
 *    moment the writer types (never a chip hovering over live text).
 *  - Send is a no-op (disabled) with empty text AND no chips; enabled once there
 *    is text OR at least one chip.
 *  - While a post is in flight OR a reply is streaming the composer LOCKS
 *    (disabled-with-reason) so a second turn can't jump the queue.
 *  - The parent can pre-fill the box (text + addressed) through the imperative
 *    `ComposerHandle.prefill` — the ask-the-room verbs drive it.
 *  - The textarea autosizes up to ~140px, matching the prototype.
 */
import {
  forwardRef,
  useCallback,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import type { TableAddressed } from '../api';
import { parseMention } from './mentionAddress';
import { QuoteTray } from './QuoteTray';
import type { Quote } from './quotes';

/** The default fragment-only message when the writer sends chips with no prose.
 *  Keeps the send affordance live for a chips-only turn while satisfying the
 *  backend's non-blank-text rule (mirrors the prototype's "(brought…)"). */
const BROUGHT_ONLY_TEXT = '(brought to the table)';

// The composer is now the reclaimed full-width text pane (the persona segment
// moved up beside "Ask for a read", GW3.6 slice 2), so the box can grow taller
// before it starts scrolling internally.
const MAX_TEXTAREA_PX = 220;

/**
 * Idle suggestion chips — honest to Phase-2 capability. The room can only read
 * what is ON THE TABLE (the quote chips), so the chips are QUOTE-AWARE:
 *
 *  - With NOTHING on the table, the only honest seed is a META prompt — a chip
 *    that promised "what's the weakest paragraph here?" would imply the room can
 *    see the whole draft, which it can't. So we offer one chip that helps the
 *    writer get started: bring a passage over.
 *  - With a passage ON the table, the persona-addressed chips become real: the
 *    Editor/Writer answer ABOUT that passage.
 *
 * Labels avoid the persona words in a name-based query collision only where they
 * must; the quote chips name the persona plainly ("Ask the Editor…") because
 * that is the honest description of what happens.
 */
interface Suggestion {
  label: string;
  text: string;
  addressed: TableAddressed;
}

/** A passage is on the table — the room can actually read THIS. (The old
 *  no-quote "What should I bring to the table first?" chip was removed in
 *  GW3.6 slice 2 — it only copied its own text into the box; the empty-table
 *  hint below already tells the writer to bring a passage over.) */
const QUOTE_SUGGESTIONS: readonly Suggestion[] = [
  {
    label: 'Ask the Editor about this passage',
    text: 'What do you make of this passage?',
    addressed: 'editor',
  },
  {
    label: 'Ask the Writer to tighten this',
    text: 'Can you tighten this?',
    addressed: 'writer',
  },
];

/** The imperative surface the parent (verbs / suggestion wiring) drives. */
export interface ComposerHandle {
  /** Replace the box text + persona, then focus the textarea (cursor at end). */
  prefill: (text: string, addressed: TableAddressed) => void;
}

export interface ComposerProps {
  /** Fragments on the table, rendered as chips above the textarea. */
  quotes: Quote[];
  /** Remove the chip at `index`. */
  onRemoveQuote: (index: number) => void;
  /** Tray chip to flash on a duplicate re-bring (threaded to QuoteTray). */
  flashIndex?: number | null;
  /** Bumped to retrigger the flash even when flashIndex is unchanged. */
  flashSignal?: number;
  /** True while a post is in flight OR a reply streams — locks the composer. */
  sending: boolean;
  /**
   * The addressed persona (`editor` / `writer` / `both`). Controlled by the
   * parent so the persona segmented control can live beside "Ask for a read"
   * (GW3.6 slice 2) while submit/prefill/@-mention routing still agree on it.
   */
  addressed: TableAddressed;
  /** Set the addressed persona — an @-mention or a prefill reflects into it. */
  onAddressedChange: (addressed: TableAddressed) => void;
  /**
   * Send the turn: the trimmed text and the selected persona. May be async; the
   * composer clears the textarea optimistically and RESTORES the writer's words
   * if the returned promise rejects, so a failed post never loses their text.
   */
  onSend: (text: string, addressed: TableAddressed) => void | Promise<unknown>;
}

export const Composer = forwardRef<ComposerHandle, ComposerProps>(function Composer(
  { quotes, onRemoveQuote, sending, addressed, onAddressedChange, onSend, flashIndex = null, flashSignal = 0 },
  ref,
) {
  const [text, setText] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Autosize like the prototype: reset to auto, then grow to content up to the
  // cap. Runs after every value change (and on mount).
  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_TEXTAREA_PX)}px`;
  }, [text]);

  // The ONE prefill path: set text + persona and focus the box with the caret at
  // the end so the writer can edit before sending. Both the imperative `prefill`
  // (ask-the-room verbs) and a suggestion-chip click go through it — one code path.
  const applyPrefill = useCallback((nextText: string, nextAddressed: TableAddressed) => {
    setText(nextText);
    onAddressedChange(nextAddressed);
    // Focus after the value commits so the caret lands at the end.
    requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(nextText.length, nextText.length);
    });
  }, [onAddressedChange]);

  useImperativeHandle(ref, () => ({ prefill: applyPrefill }), [applyPrefill]);

  // Parse the leading @handle ONCE per keystroke so Send-gating, the persona
  // routing, and submit all agree. A bare "@Editor" has an empty body, so it
  // must NOT keep Send live on its own — otherwise Send looks armed but does
  // nothing (the dead-Send bug). Chips are still enough to send a chips-only turn.
  const parsed = useMemo(() => parseMention(text.trim()), [text]);
  const hasBody = parsed.text.trim().length > 0;
  const canSend = !sending && (hasBody || quotes.length > 0);
  // Suggestions seed an empty box — hidden the instant the writer types anything.
  // Only shown when a passage is on the table: the room can only read what's been
  // brought over, so the chips are the honest quote-aware ones. With nothing on
  // the table the empty-table hint (below) covers the empty state.
  const showSuggestions = text.length === 0 && !sending && quotes.length > 0;
  const suggestions = QUOTE_SUGGESTIONS;

  const fillFromSuggestion = (s: Suggestion): void => applyPrefill(s.text, s.addressed);

  const submit = (): void => {
    if (!canSend) return;
    // A leading @Editor/@Writer/@Both routes this turn to that persona via the
    // existing `addressed` field and is stripped from the sent text (GW3.1 #3).
    // Reuse the memoized parse (same input, `text.trim()`) that gated Send.
    const body = parsed.text.trim();
    // A lone "@Editor" with no message and nothing on the table is a no-op.
    if (!body && quotes.length === 0) return;
    const nextAddressed = parsed.addressed ?? addressed;
    // Reflect the resolved target in the persona picker — not a hidden mode.
    if (parsed.addressed && parsed.addressed !== addressed) onAddressedChange(parsed.addressed);
    // Chips with no prose still send — with a placeholder so the backend's
    // non-blank-text rule is satisfied.
    const payload = body || BROUGHT_ONLY_TEXT;
    // Clear optimistically so the textarea is empty while the post is in flight,
    // but keep the RAW text to restore verbatim if the send fails — the writer's
    // words are never lost to a dropped request.
    const previous = text;
    setText('');
    Promise.resolve(onSend(payload, nextAddressed)).catch(() => {
      setText(previous);
    });
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>): void => {
    // `isComposing` guards against sending mid-IME: pressing Enter to commit a
    // Japanese/Chinese/Korean composition must NOT also post the turn.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <div className="bp-composer">
      <QuoteTray
        quotes={quotes}
        onRemove={onRemoveQuote}
        flashIndex={flashIndex}
        flashSignal={flashSignal}
      />
      {showSuggestions && (
        <div
          className="bp-suggest-row"
          data-testid="bp-suggest-row"
          role="group"
          aria-label="Prompt suggestions"
        >
          {suggestions.map((s) => (
            <button
              key={s.label}
              type="button"
              className="bp-suggest-chip"
              data-addressed={s.addressed}
              onClick={() => fillFromSuggestion(s)}
            >
              {s.label}
            </button>
          ))}
        </div>
      )}
      <div className="bp-composer-main">
        <textarea
          ref={textareaRef}
          className="bp-composer-input"
          value={text}
          rows={2}
          placeholder="Say something to the table…"
          disabled={sending}
          aria-label="Message the table"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button
          type="button"
          className="bp-send"
          disabled={!canSend}
          title={sending ? 'Sending…' : undefined}
          aria-label="Send"
          onClick={submit}
        >
          {sending ? 'Sending…' : 'Send'}
        </button>
      </div>
      {/* No passage on the table yet: a quiet reminder that the room can only
          read what's been brought over. Shown once the writer starts typing
          (the empty-box starter chips cover the empty state). Hidden while a
          turn is in flight — a locked composer shouldn't nag (F16). Never gates
          Send. */}
      {quotes.length === 0 && !showSuggestions && !sending && (
        <p className="bp-noquote-hint" data-testid="bp-noquote-hint">
          Tip: select a passage and Bring it to the table so the Editor can read it.
        </p>
      )}
    </div>
  );
});

Composer.displayName = 'Composer';
