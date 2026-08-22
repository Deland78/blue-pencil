/**
 * SearchBar — the shared find (& replace) control strip (GW3 Phase 4, Task 11).
 *
 * ONE presentational bar behind every find surface: the manuscript and concept
 * (writable → the replace row renders), the three read-only galley docs, and the
 * conversation (find-only). It owns no search logic — the caller wires the
 * primitives (query state, count, next/prev, replace) and the bar renders them
 * with the desk's paper/ink chrome and a full a11y contract:
 *   · role="search"; the query input is labelled and announces its count;
 *   · prev/next are real disabled-when-empty controls (no dead buttons);
 *   · case + whole-word are aria-pressed toggles with text glyphs (never hue);
 *   · Esc closes; Enter/Shift+Enter step next/prev; the replace input's Enter
 *     replaces the current match.
 *
 * Every DM5 state lives here: an empty "No matches", the ">cap — showing first
 * N" honest cap notice, a caller-driven loading label (the conversation paging
 * "searching the whole conversation…"), and a fetch-failure error with Retry.
 */
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { SEARCH_MATCH_CAP, type SearchCount } from './searchPlugin';

export interface SearchBarProps {
  /** The current query string (controlled by the caller). */
  query: string;
  onQueryChange: (q: string) => void;
  caseSensitive: boolean;
  onToggleCase: () => void;
  wholeWord: boolean;
  onToggleWholeWord: () => void;
  /** The match count to display; null before any query has been run. */
  count: SearchCount | null;
  onNext: () => void;
  onPrev: () => void;
  onClose: () => void;
  /**
   * When true, the replace row renders (Manuscript + Concept only — the spec's
   * writer-holds-the-pen narrowing). Read-only docs + the conversation omit it.
   */
  writable?: boolean;
  onReplaceCurrent?: (replacement: string) => void;
  onReplaceAll?: (replacement: string) => void;
  /** A busy state driven by the caller (the conversation's full-thread paging). */
  loading?: boolean;
  loadingLabel?: string;
  /** A fetch-failure the caller wants surfaced, with a retry affordance. */
  error?: string | null;
  onRetry?: () => void;
  /** Names the scope for the input's accessible label (e.g. "the Manuscript"). */
  scopeLabel?: string;
  /** 'paper' (galley, default) or 'ink' (the table) chrome. */
  tone?: 'paper' | 'ink';
  /**
   * Bumped by the caller to (re)focus the query input — the second Ctrl+F while
   * the bar is already open re-focuses rather than reopening (Task 14).
   */
  focusSignal?: number;
}

export function SearchBar({
  query,
  onQueryChange,
  caseSensitive,
  onToggleCase,
  wholeWord,
  onToggleWholeWord,
  count,
  onNext,
  onPrev,
  onClose,
  writable = false,
  onReplaceCurrent,
  onReplaceAll,
  loading = false,
  loadingLabel = 'Searching…',
  error = null,
  onRetry,
  scopeLabel,
  tone = 'paper',
  focusSignal = 0,
}: SearchBarProps) {
  const [replacement, setReplacement] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);

  // Focus the query input on mount and whenever the caller re-signals (2nd Ctrl+F).
  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, [focusSignal]);

  const hasQuery = query.length > 0;
  const total = count?.total ?? 0;
  const hasMatches = total > 0;
  const showNoMatches = hasQuery && !loading && !error && count !== null && total === 0;
  const capped = Boolean(count?.capped);

  const onBarKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      onClose();
    }
  };

  const onQueryKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (e.shiftKey) onPrev();
      else onNext();
    }
  };

  const onReplaceKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (hasMatches) onReplaceCurrent?.(replacement);
    }
  };

  return (
    <div
      className={`bp-search-bar bp-search-${tone}`}
      role="search"
      aria-label={scopeLabel ? `Search ${scopeLabel}` : 'Search'}
      data-testid="bp-search-bar"
      onKeyDown={onBarKeyDown}
    >
      <div className="bp-search-row">
        <span className="bp-search-mark" aria-hidden="true">⌕</span>
        <input
          ref={inputRef}
          type="text"
          className="bp-search-input"
          data-testid="bp-search-input"
          placeholder={scopeLabel ? `Find in ${scopeLabel}…` : 'Find…'}
          aria-label={scopeLabel ? `Find in ${scopeLabel}` : 'Find'}
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          onKeyDown={onQueryKeyDown}
        />

        {/* Prev · "N of M" · Next — the counter sits BETWEEN the arrows so the
            match position reads as ‹ 3 of 12 › (GW3.6 UAT 6). */}
        <div className="bp-search-nav">
          <button
            type="button"
            className="bp-search-iconbtn"
            data-testid="bp-search-prev"
            aria-label="Previous match"
            disabled={!hasMatches}
            onClick={onPrev}
          >
            ‹
          </button>

          <span className="bp-search-count" data-testid="bp-search-count" aria-live="polite">
            {loading ? (
              <span className="bp-search-loading" data-testid="bp-search-loading">
                <span className="bp-search-dot" />
                <span className="bp-search-dot" />
                <span className="bp-search-dot" />
                <span className="bp-search-loading-label">{loadingLabel}</span>
              </span>
            ) : error ? (
              <span className="bp-search-count-err">Search paused</span>
            ) : showNoMatches ? (
              <span data-testid="bp-search-nomatch">No matches</span>
            ) : hasMatches ? (
              <span data-testid="bp-search-tally">
                {count!.current} of {total}
              </span>
            ) : (
              <span className="bp-search-count-hint">&nbsp;</span>
            )}
          </span>

          <button
            type="button"
            className="bp-search-iconbtn"
            data-testid="bp-search-next"
            aria-label="Next match"
            disabled={!hasMatches}
            onClick={onNext}
          >
            ›
          </button>
        </div>

        <div className="bp-search-toggles">
          <button
            type="button"
            className={`bp-search-toggle${caseSensitive ? ' bp-on' : ''}`}
            data-testid="bp-search-case"
            aria-pressed={caseSensitive}
            aria-label="Match case"
            title="Match case"
            onClick={onToggleCase}
          >
            Aa
          </button>
          <button
            type="button"
            className={`bp-search-toggle${wholeWord ? ' bp-on' : ''}`}
            data-testid="bp-search-word"
            aria-pressed={wholeWord}
            aria-label="Whole word"
            title="Whole word"
            onClick={onToggleWholeWord}
          >
            ‹W›
          </button>
        </div>

        <button
          type="button"
          className="bp-search-close"
          data-testid="bp-search-close"
          aria-label="Close search"
          onClick={onClose}
        >
          ×
        </button>
      </div>

      {capped && !loading && !error && (
        <p className="bp-search-cap" data-testid="bp-search-cap" role="status">
          Showing the first {SEARCH_MATCH_CAP} of {total} matches — narrow the search to reach the rest.
        </p>
      )}

      {error && (
        <div className="bp-search-error" data-testid="bp-search-error" role="alert">
          <span className="bp-search-error-text">{error}</span>
          {onRetry && (
            <button
              type="button"
              className="bp-search-retry"
              data-testid="bp-search-retry"
              onClick={onRetry}
            >
              Retry
            </button>
          )}
        </div>
      )}

      {writable && (
        <div className="bp-search-replace-row" data-testid="bp-search-replace-row">
          <span className="bp-search-mark bp-search-mark-quiet" aria-hidden="true">⇥</span>
          <input
            type="text"
            className="bp-search-input"
            data-testid="bp-search-replace-input"
            placeholder="Replace with…"
            aria-label="Replace with"
            value={replacement}
            onChange={(e) => setReplacement(e.target.value)}
            onKeyDown={onReplaceKeyDown}
          />
          <button
            type="button"
            className="bp-search-repl-btn"
            data-testid="bp-search-replace"
            disabled={!hasMatches}
            onClick={() => onReplaceCurrent?.(replacement)}
          >
            Replace
          </button>
          <button
            type="button"
            className="bp-search-repl-btn"
            data-testid="bp-search-replace-all"
            disabled={!hasMatches}
            onClick={() => onReplaceAll?.(replacement)}
          >
            Replace all
          </button>
        </div>
      )}
    </div>
  );
}
