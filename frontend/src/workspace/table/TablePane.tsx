/**
 * TablePane (GW3 Phase 2, "The Desk", Task 7).
 *
 * The live right pane: the desk transcript (a script transcript) over a composer.
 * Phase 2 the Editor and Writer answer — their replies STREAM in turn by turn —
 * so the thread is the persisted turns MERGED with the live streaming rows.
 *
 * Behaviour:
 *  - On mount (and project switch) it rehydrates via `listAllTableTurns`, with
 *    honest loading / error (Retry) / empty-first-run states.
 *  - Sending posts the author turn, appends the STORED turn (server wins — real
 *    id + atomic seq), and drives `useTableStream` on the returned `job_id`
 *    (null when nobody was addressed → nothing streams).
 *  - The thread renders persisted turns merged with `liveTurns`, deduped by seq
 *    (PERSISTED WINS). Streaming rows show a handwriting caret.
 *  - When the reply job SETTLES (completes cleanly OR fails — a failed leg still
 *    bills) it folds the AI turns into the persisted list (a TAIL refetch on a
 *    clean finish, a full rehydrate on failure), clears the job, and calls
 *    `onTurnSettled` so the cost meter refreshes — event-driven, no polling.
 *  - A failed / lost stream renders an in-thread error slip: a sanitized message
 *    with Retry (re-submits the exact last input) or, on connectionLost, an
 *    honest refresh. Never dead air, never raw provider text.
 *  - Quote chips ride on the POST; on success the parent clears the tray (`onSent`).
 */
import {
  Fragment,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import {
  listAllTableTurns,
  listTableTurns,
  clearTableTurns,
  postTableTurn,
  replyTableTurn,
  interjectTableTurn,
  requestLetter,
  getConcept,
  steerRiff,
  listJobs,
  getJob,
  toWireQuote,
  errText,
  ManuscriptApiError,
  TABLE_PAGE_LIMIT,
  type TableTurn,
  type TableAddressed,
  type TableTurnRequest,
} from '../api';
import { ChatTurn } from './ChatTurn';
import { Composer, type ComposerHandle } from './Composer';
import { PersonaSegment } from './PersonaSegment';
import { useTableStream, STREAM_FAILED_MESSAGE } from './useTableStream';
import type { Quote } from './quotes';
import { SearchBar } from '../search/SearchBar';
import { useDomFind } from '../search/useDomFind';
import type { SearchCount } from '../search/searchPlugin';

/** The visible reason the "Ask for a read" control is disabled while busy. */
const ASK_READ_BUSY_REASON = 'The table is busy — one read at a time.';

/** Honest notice when a structured verb (Show me the fix / Continue / Tighten) is
 *  fired while the table is mid-reply — the post would 409, so surface it (J). */
const STRUCTURED_BUSY_MESSAGE =
  'Wait for the current reply — or type it, and the table will pick it up.';

/** The honest note when a steer is attempted while a turn is streaming. A steer
 *  can no longer land mid-reply (the backend 409s instead of the old false
 *  "picked up mid-riff" queue) — so we tell the writer to wait, and re-attach to
 *  the running turn so they watch it finish. */
const STEER_BUSY_MESSAGE =
  'The table is mid-reply — wait for it to finish, then steer again.';

/** Post-accept enrichment poll (review E): cadence + ceiling for watching the
 *  fact/anchor extraction job so the resulting slips land on their own. */
const ENRICH_POLL_INTERVAL_MS = 3_000;
const ENRICH_POLL_MAX_MS = 60_000;
const ENRICH_TERMINAL = new Set(['done', 'failed', 'canceled']);

/** The last input the writer sent — remembered so the error slip can re-submit it. */
interface SentInput {
  text: string;
  quotes: Quote[];
  addressed: TableAddressed;
  /** Phase 3: a structured draft request (proposal / append) rides on the turn. */
  request?: TableTurnRequest;
}

/**
 * The imperative surface WorkspacePage drives from the LEFT selection toolbar
 * (the Phase-3 structured verbs live over there, but the post + stream wiring
 * lives here). `postStructured` posts an author turn addressed to the Writer with
 * the selection as its quote and a `request` leg — the Writer answers with a slip.
 */
export interface TablePaneHandle {
  postStructured: (quote: Quote, opts: { mode: TableTurnRequest['mode']; text: string }) => void;
  /** Open the conversation find bar (Ctrl+F scoped to the table, Task 14). */
  openSearch: () => void;
  /** Re-focus the already-open find input (a second Ctrl+F). */
  focusSearch: () => void;
  /** True while the conversation find bar is open (WorkspacePage scoping). */
  isSearchOpen: () => boolean;
  /**
   * GW 3.4: watch an externally-fired job (a canon crosscheck) on the SAME
   * bounded enrichment poll an accept uses — on terminal (or the cap) the tail
   * refetches, so the resulting `continuity` slip lands promptly without an
   * unrelated interaction. A no-op for an empty id.
   */
  watchEnrichment: (jobId: string) => void;
}

export interface TablePaneProps {
  projectId: string;
  /** Fragments the writer has brought over (owned by WorkspacePage). */
  quotes: Quote[];
  /** Remove the chip at `index` from the table. */
  onRemoveQuote: (index: number) => void;
  /** Called after a turn posts — with the exact quotes that rode on it so the
   *  parent clears only those chips (a chip added mid-post survives). */
  onSent: (sent: Quote[]) => void;
  /** Tray chip to flash on a duplicate re-bring (threaded to QuoteTray). */
  flashIndex?: number | null;
  /** Bumped to retrigger the flash even when flashIndex is unchanged. */
  flashSignal?: number;
  /** Jump + flash the galley to a cited fragment (a citation chip click). */
  onGotoCite?: (doc: string, refId: string) => void;
  /**
   * Fired when a reply job SETTLES — completed OR failed. A failed leg still
   * bills, so the cost meter must refetch on either outcome (no polling).
   */
  onTurnSettled?: () => void;
  /**
   * Phase 3: an accepted proposal/append applied — refresh the galley Manuscript
   * and flash the landed block (threaded down to each <ProposalSlip>).
   */
  onProposalApplied?: (blockId?: string) => void;
  /**
   * Phase 3: a `letter` reply settled — WorkspacePage re-fetches the review so
   * the galley Letter doc shows the new letter. Fired alongside `onTurnSettled`
   * ONLY when the settled job was a letter job (an "Ask for a read").
   */
  onLetterSettled?: () => void;
  /**
   * Task 8 c1: live manuscript emptiness, READ AT CLICK-TIME (not a snapshot).
   * `true` = the manuscript is empty → "Ask for a read" offers the concept read
   * instead; `false` = has prose → a normal manuscript read; `null`/undefined =
   * unknown (pre-load) → treated as NOT-empty (a manuscript read). Owned by
   * WorkspacePage, which reads it off the live word-count store.
   */
  getManuscriptEmpty?: () => boolean | null;
  /**
   * GW3.5: the galley doc the writer is currently working in, READ AT SEND-TIME
   * (not a snapshot). Stamps each message's `context_doc` so the personas read
   * doc-aware (concept tab → full concept), and routes "Ask for a read" to a
   * concept read on the Concept tab. Owned by WorkspacePage (its `activeDoc`).
   */
  getActiveDoc?: () => string | null;
  /** Imperative handle to the composer, so verbs / suggestions can pre-fill it. */
  composerRef?: React.Ref<ComposerHandle>;
  /** Imperative handle to the pane — the Phase-3 structured verbs post through it. */
  paneRef?: React.Ref<TablePaneHandle>;
}

/**
 * Reconcile a freshly-fetched transcript snapshot with the current local turns
 * so a rehydrate never clobbers newer local state. The persisted snapshot wins
 * for every id it carries; local turns the snapshot doesn't yet know about —
 * still-optimistic rows (seq < 0) or turns already reconciled PAST the
 * snapshot's high-water seq — survive and append after it. This covers a send
 * that lands while a (slower) rehydrate is in flight: the stale snapshot can't
 * drop the reconciled turn.
 */
function mergeTurns(stored: TableTurn[], local: TableTurn[]): TableTurn[] {
  if (local.length === 0) return stored;
  const storedIds = new Set(stored.map((t) => t.id));
  const maxStoredSeq = stored.reduce((m, t) => Math.max(m, t.seq), -1);
  const survivors = local.filter(
    (t) => !storedIds.has(t.id) && (t.seq < 0 || t.seq > maxStoredSeq),
  );
  return [...stored, ...survivors];
}

/**
 * Fold a TAIL snapshot (only the turns with seq > the max known real seq — a
 * completion refetch never needs the whole transcript again) into the current
 * list: drop any local row a tail turn now authoritatively supersedes (same
 * seq), then append the tail in order. Tail seqs are all above the max known
 * real seq, so this is an append with the reply's AI turns landing at the end.
 */
function mergeTail(existing: TableTurn[], tail: TableTurn[]): TableTurn[] {
  if (tail.length === 0) return existing;
  const tailSeqs = new Set(tail.map((t) => t.seq));
  const kept = existing.filter((t) => !tailSeqs.has(t.seq));
  return [...kept, ...tail];
}

/**
 * A render key stable across a turn's live→persisted transition: keyed by SEQ
 * (identical in both the live and the persisted render path) so a slip that
 * settles from streaming into the durable list never REMOUNTS — a remount would
 * wipe ProposalSlip's in-flight local decision state mid-decision. Optimistic
 * author rows (seq < 0, no real seq yet) fall back to their temp id.
 */
function turnKey(t: { seq: number; id?: string }): string {
  return t.seq >= 0 ? `t-${t.seq}` : t.id ?? `t-${t.seq}`;
}

/**
 * A persisted `speaker: 'system'` turn whose `payload.error` is truthy is the
 * DURABLE record of a failed reply leg (backend Phase-2 contract). The table
 * renders these as an in-thread error slip (not a normal system chat row) whose
 * Retry re-runs the reply for `payload.reply_to`.
 */
function isErrorSystemTurn(t: TableTurn): boolean {
  return t.speaker === 'system' && Boolean(t.payload?.error);
}

/** The author seq a failed system turn points its Retry at (or null). */
function replyToSeq(t: TableTurn): number | null {
  const raw = t.payload?.reply_to;
  return typeof raw === 'number' ? raw : null;
}

/**
 * A 409 from POST /turns or /reply means "a table.turn job is already running";
 * the sanitized structured detail carries the running `job_id` to re-attach to.
 * Any other error returns null (handled as a normal failure).
 */
function reattachJobIdFromError(err: unknown): string | null {
  if (err instanceof ManuscriptApiError && err.status === 409) {
    const data = err.detailData as { job_id?: unknown } | undefined;
    if (data && typeof data.job_id === 'string') return data.job_id;
  }
  return null;
}

export function TablePane({
  projectId,
  quotes,
  onRemoveQuote,
  onSent,
  flashIndex = null,
  flashSignal = 0,
  onGotoCite,
  onTurnSettled,
  onProposalApplied,
  onLetterSettled,
  getManuscriptEmpty,
  getActiveDoc,
  composerRef,
  paneRef,
}: TablePaneProps): React.ReactElement {
  const [turns, setTurns] = useState<TableTurn[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [posting, setPosting] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  // The reply job to stream (null = idle / nobody addressed → nothing streams).
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  // An addressed author turn whose reply job failed to START (job_id null): the
  // turn is kept and an inline "the reply couldn't start — retry" affordance is
  // offered for its seq. Cleared once a reply (re)starts.
  const [stalledSeq, setStalledSeq] = useState<number | null>(null);
  // True while we're resuming a reply job we ADOPTED on mount (a job left
  // running by a reload) — drives the honest "reconnecting" note.
  const [reattached, setReattached] = useState(false);
  // A separate, honest error line for the "Ask for a read" affordance (a 409
  // "a review/turn is already running" surfaces the server's message here).
  const [letterError, setLetterError] = useState<string | null>(null);
  // Clear-the-chat (GW3.6 slice 3): a two-step confirm, since it's a hard delete.
  const [confirmingClear, setConfirmingClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [clearError, setClearError] = useState<string | null>(null);
  // Task 8 c1: the empty-manuscript read affordance. `null` = no affordance;
  // `offer` = the "read your concept instead?" card (a non-empty concept exists);
  // `nothing` = the honest "nothing to read yet" notice (both docs empty). Never
  // shown while the manuscript has prose (that path fires a manuscript read).
  const [readOffer, setReadOffer] = useState<'offer' | 'nothing' | null>(null);
  // A visible notice when a structured verb is fired while the table is busy
  // (it would 409) — never a silent vanish.
  const [structuredBusyNote, setStructuredBusyNote] = useState<string | null>(null);
  // True while the ACTIVE job is a letter job (an "Ask for a read"): when it
  // settles we also fire `onLetterSettled` so the galley re-fetches the review.
  const letterJobRef = useRef(false);

  // ---- riff steer (Phase 4) ------------------------------------------------
  // The one-line steer input lives on the riff GROUP (a steer restarts the
  // exchange), opened by a pitch's "Steer…" and keyed on the riff ROOT seq.
  const [steerOpenFor, setSteerOpenFor] = useState<number | null>(null);
  const [steerText, setSteerText] = useState('');
  const [steerBusy, setSteerBusy] = useState(false);
  const [steerError, setSteerError] = useState<string | null>(null);

  // ---- conversation find (find-only, Task 13) ------------------------------
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchCase, setSearchCase] = useState(false);
  const [searchWord, setSearchWord] = useState(false);
  const [searchCount, setSearchCount] = useState<SearchCount | null>(null);
  const [searchFocusSignal, setSearchFocusSignal] = useState(0);
  // Paging the WHOLE thread on open: the loading + fetch-failure states (DM5).
  const [searchPaging, setSearchPaging] = useState(false);
  const [searchLoadError, setSearchLoadError] = useState<string | null>(null);

  const tempIdRef = useRef(0);
  const threadRef = useRef<HTMLDivElement>(null);
  // The addressed persona is owned here (GW3.6 slice 2) so its segmented control
  // can sit beside "Ask for a read" while the Composer's submit / prefill /
  // @-mention routing stay in sync with it.
  const [addressed, setAddressed] = useState<TableAddressed>('editor');
  // Mirror the current turns so a settle effect can read the max known seq
  // WITHOUT taking `turns` as a dep (which would re-run the effect every turn).
  const turnsRef = useRef<TableTurn[]>([]);
  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);
  // The seq of the most recent ADDRESSED author turn — the error-slip Retry
  // re-runs the reply for THIS seq (never posts a new author turn).
  const lastAuthorSeqRef = useRef<number | null>(null);

  const {
    liveTurns,
    streaming,
    failed,
    error: streamError,
    connectionLost,
    reset,
  } = useTableStream({ jobId: activeJobId, projectId });

  const rehydrate = useCallback(() => {
    let active = true;
    void (async () => {
      setLoading(true);
      setError(null);
      // A (re)load is a fresh slate: a prior send error belongs to the session
      // before it, so clear it here. Same for any pending read-offer/notice —
      // this is the project-change reset (rehydrate re-runs when projectId
      // changes), so the offer can't leak across projects.
      setSendError(null);
      setReadOffer(null);
      try {
        const stored = await listAllTableTurns(projectId);
        // Merge, don't replace: a send that reconciled while this (re)load was
        // in flight must not be dropped by the stale snapshot.
        if (active) setTurns((prev) => mergeTurns(stored, prev));
      } catch (err) {
        if (active) setError(errText(err, 'Could not load the table'));
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [projectId]);

  // Rehydrate on mount + whenever the project changes.
  useEffect(() => rehydrate(), [rehydrate]);

  // A settle refetch fetches only the TAIL — the turns past the max known real
  // seq (the reply's AI leg[s]) — and merges them, instead of paging the whole
  // transcript again. Full rehydrate stays for mount / manual refresh.
  const refetchTail = useCallback(async (): Promise<void> => {
    const maxKnownSeq = turnsRef.current.reduce((m, t) => Math.max(m, t.seq), 0);
    const tail = await listTableTurns(projectId, maxKnownSeq, TABLE_PAGE_LIMIT);
    setTurns((prev) => mergeTail(prev, tail));
  }, [projectId]);

  // A STORED-WINS full re-read (not a tail-only append). A tail refetch only pulls
  // turns with seq > max, so mutations to EXISTING turns are invisible to it —
  // a Take stamping `proposal_seq` on its pitch, a steer flipping still-pending
  // pitches to `superseded`, a slip's state flip (J2). After those, re-read the
  // whole transcript and let `mergeTurns` reconcile (stored wins for every id it
  // carries; optimistic + past-the-snapshot local rows survive), so the fresh
  // payloads land without clobbering newer local state.
  const refetchMerged = useCallback(async (): Promise<void> => {
    const stored = await listAllTableTurns(projectId);
    setTurns((prev) => mergeTurns(stored, prev));
  }, [projectId]);

  // Clear the conversation (GW3.6 slice 3, hard delete). Guarded server-side
  // (409 while a job runs) AND client-side (the button is disabled while busy);
  // on success the thread hard-resets to empty so the personas start fresh.
  const handleClear = useCallback(async (): Promise<void> => {
    setClearError(null);
    setClearing(true);
    try {
      await clearTableTurns(projectId);
      setTurns([]);
      setActiveJobId(null);
      setConfirmingClear(false);
      // A hard wipe must also dismiss the transient banners (mirrors refreshTable),
      // else a "reply couldn't start" retry banner survives the wipe and its Retry
      // fires against a turn that no longer exists.
      setStalledSeq(null);
      setReadOffer(null);
      setSendError(null);
      setLetterError(null);
    } catch (err) {
      setClearError(errText(err, 'Could not clear the conversation'));
    } finally {
      setClearing(false);
    }
  }, [projectId]);

  // ---- post-accept enrichment poll (review E) -----------------------------
  // An accept enqueues fact/anchor extraction; its slips only exist once that
  // job finishes. Watch the returned job id on a BOUNDED poll (every ~3s, ≤60s)
  // and, on terminal-or-cap, refetch the tail + settle the cost meter so the new
  // slips appear WITHOUT an unrelated interaction. One active poll per pane — a
  // newer accept's job id replaces the old poll; cleared on unmount.
  const enrichPollRef = useRef<{ jobId: string; timer: number } | null>(null);
  const clearEnrichPoll = useCallback(() => {
    if (enrichPollRef.current) {
      window.clearTimeout(enrichPollRef.current.timer);
      enrichPollRef.current = null;
    }
  }, []);
  const startEnrichmentPoll = useCallback(
    (jobId: string) => {
      if (!jobId) return;
      clearEnrichPoll();
      const deadline = Date.now() + ENRICH_POLL_MAX_MS;
      const settle = () => {
        clearEnrichPoll();
        void refetchTail().catch(() => {
          /* honest fallback — the slips are on the server; a refresh recovers */
        });
        onTurnSettled?.();
      };
      const tick = async (): Promise<void> => {
        let terminal = false;
        try {
          const job = await getJob(jobId);
          terminal = ENRICH_TERMINAL.has(job.status);
        } catch {
          terminal = true; // stop on a fetch error rather than spin
        }
        // A newer poll replaced this one while getJob was in flight — stand down.
        if (enrichPollRef.current?.jobId !== jobId) return;
        if (terminal || Date.now() >= deadline) {
          settle();
          return;
        }
        const timer = window.setTimeout(() => void tick(), ENRICH_POLL_INTERVAL_MS);
        enrichPollRef.current = { jobId, timer };
      };
      const timer = window.setTimeout(() => void tick(), ENRICH_POLL_INTERVAL_MS);
      enrichPollRef.current = { jobId, timer };
    },
    [clearEnrichPoll, refetchTail, onTurnSettled],
  );
  // Tear the poll down on unmount / project switch.
  useEffect(() => clearEnrichPoll, [clearEnrichPoll]);

  // Mount re-attach (job lifecycle honesty): a reply job left QUEUED/RUNNING by
  // a reload is still writing on the server. Adopt it so its stream resumes,
  // with an honest in-thread note — never silent dead air over a live reply.
  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        // Scan BOTH a running reply (table.turn) AND a running table-sourced
        // review (a letter — an "Ask for a read" job carries params.source:"table").
        const [turnJobs, reviewJobs] = await Promise.all([
          listJobs(projectId, { jobType: 'table.turn' }),
          listJobs(projectId, { jobType: 'review' }),
        ]);
        if (!active) return;
        const isLive = (j: { status: string }) => j.status === 'queued' || j.status === 'running';
        const liveTurn = turnJobs.find(isLive);
        const liveReview = reviewJobs.find(
          (j) => isLive(j) && (j.params as { source?: unknown } | undefined)?.source === 'table',
        );
        const live = liveTurn ?? liveReview;
        if (live) {
          // A resumed LETTER job must fire onLetterSettled when it settles, and
          // locks "Ask for a read" (activeJobId → jobBusy) while adopted.
          if (!liveTurn && liveReview) letterJobRef.current = true;
          // Don't clobber a job a fresh send already owns.
          setActiveJobId((prev) => prev ?? live.id);
        }
        setReattached(Boolean(live));
      } catch {
        // Best-effort — the transcript still rehydrated above.
        if (active) setReattached(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [projectId]);

  // The live streaming rows the persisted list doesn't yet carry (dedup by seq,
  // PERSISTED WINS): a live row whose seq is already persisted is dropped.
  const liveExtra = useMemo(() => {
    if (liveTurns.length === 0) return [];
    const persistedSeqs = new Set(turns.map((t) => t.seq));
    return liveTurns.filter((lt) => !persistedSeqs.has(lt.seq));
  }, [liveTurns, turns]);

  // Follow the newest line ONLY when the reader is already at the bottom. If
  // they've scrolled up to read an earlier answer, a streaming reply must NOT
  // yank them back down (UAT 7) — it shows its first lines and they scroll at
  // their own pace. `stickToBottomRef` records the reader's intent from their
  // last scroll; appending content doesn't fire a scroll event, so the intent
  // persists across stream chunks.
  const stickToBottomRef = useRef(true);
  const NEAR_BOTTOM_PX = 48;
  const onThreadScroll = useCallback(() => {
    const el = threadRef.current;
    if (!el) return;
    stickToBottomRef.current =
      el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM_PX;
  }, []);
  useLayoutEffect(() => {
    const el = threadRef.current;
    if (el && stickToBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [turns, liveExtra, loading, streaming]);

  // Job completion: when the stream flips from open → closed cleanly, fold the
  // AI turns into the persisted list, clear the job, and signal the parent so
  // the cost meter refetches. Failure / connectionLost is handled by the slip,
  // NOT here (we keep the job so the live preview + error stay put).
  const prevStreamingRef = useRef(false);
  useEffect(() => {
    const was = prevStreamingRef.current;
    prevStreamingRef.current = streaming;
    if (!was || streaming || !activeJobId || failed || connectionLost) return;
    let active = true;
    void (async () => {
      try {
        // Normally only the tail (the reply's AI turns). But a riff settle also
        // MUTATES existing pitch turns (proposal_seq recorded on Take, state flips
        // on supersede) — invisible to a tail-only refetch — so when pitches are
        // present, do a stored-wins full re-read instead (J2).
        if (turnsRef.current.some((t) => t.kind === 'riff_pitch')) {
          await refetchMerged();
        } else {
          await refetchTail();
        }
      } catch {
        // Keep the live rows as an honest fallback — the transcript is on the
        // server; a manual refresh recovers it.
      } finally {
        if (active) {
          setActiveJobId(null);
          setReattached(false);
          setStalledSeq(null);
          onTurnSettled?.();
          // A settled LETTER job → the galley must re-fetch the new review.
          if (letterJobRef.current) {
            letterJobRef.current = false;
            onLetterSettled?.();
          }
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [streaming, activeJobId, failed, connectionLost, refetchTail, refetchMerged, onTurnSettled, onLetterSettled]);

  // Stream failure (B3): a leg failed. Refetch the persisted transcript so a
  // completed leg-1 of a failed "both" renders from the durable list (and the
  // backend's system error turn appears as the in-thread slip), then reset the
  // hook to drop stale live rows + the transient failed state.
  const failedHandledRef = useRef(false);
  useEffect(() => {
    if (!failed) {
      failedHandledRef.current = false;
      return;
    }
    if (failedHandledRef.current) return;
    failedHandledRef.current = true;
    let active = true;
    void (async () => {
      try {
        // A failed leg may still have COMPLETED an earlier leg + persisted a
        // durable system-error turn: full rehydrate pulls both from the server.
        const stored = await listAllTableTurns(projectId);
        if (active) setTurns((prev) => mergeTurns(stored, prev));
      } catch {
        /* keep the live rows as an honest fallback */
      } finally {
        // A failed leg still BILLS — settle the cost meter on this path too.
        onTurnSettled?.();
        // A failed letter job: still let the galley re-fetch (the review may have
        // been created even if the letter leg failed) and clear the flag.
        if (letterJobRef.current) {
          letterJobRef.current = false;
          onLetterSettled?.();
        }
      }
    })();
    setReattached(false);
    reset();
    return () => {
      active = false;
    };
  }, [failed, projectId, reset, onTurnSettled, onLetterSettled]);

  // Append an optimistic author row and return its temp id (shared by send +
  // interject — both persist an author turn the same way).
  const appendOptimistic = useCallback(
    (input: SentInput): string => {
      const tempId = `temp-${tempIdRef.current++}`;
      const optimistic: TableTurn = {
        id: tempId,
        project_id: projectId,
        seq: -1,
        speaker: 'author',
        kind: 'text',
        text: input.text,
        quotes: input.quotes.map(toWireQuote),
        addressed: input.addressed,
        created_at: new Date().toISOString(),
      };
      setTurns((prev) => [...prev, optimistic]);
      return tempId;
    },
    [projectId],
  );

  // Re-run the reply for an EXISTING author turn (never a new author turn). Used
  // by the failed-slip Retry, the persisted system-error slip, and the stalled
  // "reply couldn't start" affordance.
  const doReply = useCallback(
    (authorSeq: number) => {
      setSendError(null);
      setStalledSeq(null);
      void (async () => {
        try {
          const { job_id } = await replyTableTurn(projectId, authorSeq);
          if (job_id) {
            // A fresh reply job — driving it resets the hook (clears failed).
            setActiveJobId(job_id);
          } else {
            // Still couldn't start — keep the honest inline retry.
            setStalledSeq(authorSeq);
          }
        } catch (err) {
          const reattach = reattachJobIdFromError(err);
          if (reattach) {
            setActiveJobId(reattach);
            return;
          }
          setSendError(errText(err, 'Could not restart the reply'));
        }
      })();
    },
    [projectId],
  );

  const doSend = useCallback(
    (input: SentInput): Promise<void> => {
      const tempId = appendOptimistic(input);
      setPosting(true);
      setSendError(null);
      setStalledSeq(null);

      return (async () => {
        try {
          const { turn, job_id } = await postTableTurn(projectId, {
            text: input.text,
            quotes: input.quotes,
            addressed: input.addressed,
            request: input.request,
            contextDoc: getActiveDoc?.() === 'concept' ? 'concept' : 'manuscript',
          });
          // Reconcile: replace the temp row with the stored turn in place (server
          // wins — its real id + atomic seq become the row's identity).
          setTurns((prev) => prev.map((t) => (t.id === tempId ? turn : t)));
          onSent(input.quotes);
          if (input.addressed) lastAuthorSeqRef.current = turn.seq;
          if (job_id) {
            // Drive the reply stream.
            setActiveJobId(job_id);
          } else if (input.addressed) {
            // Addressed, but the reply job failed to start — KEEP the author turn
            // and offer an inline retry. Never roll it back.
            setStalledSeq(turn.seq);
          }
          // (addressed == null && job_id == null → a note to the room; idle.)
        } catch (err) {
          const reattach = reattachJobIdFromError(err);
          // A reply is already running — the author turn didn't persist. Drop the
          // optimistic row and re-attach to the live job instead of erroring.
          setTurns((prev) => prev.filter((t) => t.id !== tempId));
          if (reattach) {
            setActiveJobId(reattach);
            // Re-throw (no error banner) so the composer restores the writer's
            // text — their turn wasn't posted; they can resend once the room frees.
            throw err;
          }
          setSendError(errText(err, 'Could not reach the table'));
          throw err;
        } finally {
          setPosting(false);
        }
      })();
    },
    [projectId, onSent, appendOptimistic, getActiveDoc],
  );

  // Interject: persist an author turn WITHOUT starting a reply job — a note the
  // room picks up on its next pass. Routed to while a reply is already streaming.
  const doInterject = useCallback(
    (input: SentInput): Promise<void> => {
      const tempId = appendOptimistic(input);
      setPosting(true);
      setSendError(null);

      return (async () => {
        try {
          const stored = await interjectTableTurn(projectId, {
            text: input.text,
            quotes: input.quotes,
            addressed: input.addressed,
            contextDoc: getActiveDoc?.() === 'concept' ? 'concept' : 'manuscript',
          });
          setTurns((prev) => prev.map((t) => (t.id === tempId ? stored : t)));
          onSent(input.quotes);
        } catch (err) {
          setTurns((prev) => prev.filter((t) => t.id !== tempId));
          setSendError(errText(err, 'Could not reach the table'));
          throw err;
        } finally {
          setPosting(false);
        }
      })();
    },
    [projectId, onSent, appendOptimistic, getActiveDoc],
  );

  // Composer → send: while a reply is STREAMING, a new line interjects (persists,
  // no new job); when idle it posts normally. Pull the CURRENT tray quotes on.
  const handleSend = useCallback(
    (text: string, addressed: TableAddressed): Promise<void> =>
      streaming
        ? doInterject({ text, quotes, addressed })
        : doSend({ text, quotes, addressed }),
    [streaming, doInterject, doSend, quotes],
  );

  // Phase 3: a slip's Revise submitted a regeneration job — the old slip is now
  // superseded (the slip collapses itself) and a fresh pending slip streams in
  // on the returned job id. Drive that stream (idempotent: driving a job resets
  // the hook). Guard against a null/blank id so a bad response can't strand it.
  const handleReviseStarted = useCallback((jobId: string) => {
    if (jobId) setActiveJobId(jobId);
  }, []);

  // ---- riff wiring (Phase 4) ----------------------------------------------
  // Bucket the riff/riff_pitch turns by (root, SEGMENT), then render each segment
  // block at its TRIGGER turn's position: segment 1 under the riff root, each
  // later segment under the steer author turn that launched it. Bucketing ALL
  // segments under the root rendered a later segment's legs ABOVE the steer that
  // caused them — a causal inversion that worsens per segment (K5).
  const riffBlocks = useMemo(() => {
    interface Block { root: number; segment: number; turns: TableTurn[]; isLast: boolean }
    // (root, segment) → that segment's leg/pitch turns, in seq order.
    const byRootSeg = new Map<string, Block>();
    const maxSegByRoot = new Map<number, number>();
    for (const t of turns) {
      if (t.kind !== 'riff' && t.kind !== 'riff_pitch') continue;
      const p = t.payload as { reply_to?: unknown; segment?: unknown } | undefined;
      const root = typeof p?.reply_to === 'number' ? p.reply_to : null;
      if (root === null) continue;
      const segment = typeof p?.segment === 'number' ? p.segment : 1;
      const key = `${root}:${segment}`;
      const bucket = byRootSeg.get(key);
      if (bucket) bucket.turns.push(t);
      else byRootSeg.set(key, { root, segment, turns: [t], isLast: false });
      maxSegByRoot.set(root, Math.max(maxSegByRoot.get(root) ?? 1, segment));
    }
    // The trigger turn seq for a later segment is the steer author turn whose
    // persisted `request` targets (root, segment) — see append_author_turn +
    // set_turn_request on the backend steer path.
    const steerTriggerSeq = new Map<string, number>();
    for (const t of turns) {
      const req = (t.payload as { request?: { mode?: unknown; reply_to?: unknown; segment?: unknown } } | undefined)
        ?.request;
      if (req && req.mode === 'riff' && typeof req.reply_to === 'number' && typeof req.segment === 'number') {
        steerTriggerSeq.set(`${req.reply_to}:${req.segment}`, t.seq);
      }
    }
    // triggerSeq → the block(s) that render immediately after that turn.
    const blocksByTrigger = new Map<number, Block[]>();
    for (const block of byRootSeg.values()) {
      block.isLast = block.segment === (maxSegByRoot.get(block.root) ?? block.segment);
      const triggerSeq =
        block.segment === 1
          ? block.root
          : steerTriggerSeq.get(`${block.root}:${block.segment}`) ?? block.root;
      const arr = blocksByTrigger.get(triggerSeq);
      if (arr) arr.push(block);
      else blocksByTrigger.set(triggerSeq, [block]);
    }
    for (const arr of blocksByTrigger.values()) arr.sort((a, b) => a.segment - b.segment);
    return blocksByTrigger;
  }, [turns]);

  // A pitch Take submitted a proposal job — drive its stream (same path revise
  // uses; a slip that streams in resets the hook).
  const handlePitchTaken = useCallback((jobId: string) => {
    if (jobId) setActiveJobId(jobId);
  }, []);

  // A Take whose draft job failed to START (null job_id): arm the existing
  // stalled-retry banner on the pitch's turn seq so the writer can re-run the
  // reply — never a terminally-taken pitch with no way forward (B2).
  const handlePitchStalled = useCallback((turnSeq: number) => {
    setStalledSeq(turnSeq);
  }, []);

  // Steer… on a pitch opens the group's one-line input for that riff root.
  const openSteer = useCallback((rootSeq: number) => {
    setSteerOpenFor(rootSeq);
    setSteerText('');
    setSteerError(null);
  }, []);

  // Submit the steer against the RIFF ROOT. Idle → a continuation segment job
  // ({job_id}) drives a new segment. A steer while a turn is streaming no longer
  // silently queues (the old false "picked up mid-riff" promise): the backend
  // 409s, and we re-attach to the running turn + show an honest "wait" note.
  const submitSteer = useCallback(
    async (rootSeq: number): Promise<void> => {
      const text = steerText.trim();
      if (!text) return;
      setSteerBusy(true);
      setSteerError(null);
      try {
        const res = await steerRiff(projectId, rootSeq, text);
        if ('job_id' in res && res.job_id) {
          setSteerText('');
          setSteerOpenFor(null);
          setActiveJobId(res.job_id);
        }
        // Pull the persisted steer author turn + any supersede/state flips into the
        // thread via a stored-wins re-read (a steer sets still-pending pitches to
        // `superseded` — a mutation a tail-only refetch can't see — J2).
        await refetchMerged().catch(() => {
          /* the turn is on the server; a refresh recovers it */
        });
      } catch (err) {
        // A 409 means a turn is already streaming — a steer can't land mid-reply.
        // Re-attach to the running job so the writer watches it finish, keep the
        // steer input open, and show an honest "wait" note (never a raw error).
        const reattach = reattachJobIdFromError(err);
        if (reattach) {
          setActiveJobId(reattach);
          setSteerError(STEER_BUSY_MESSAGE);
        } else {
          setSteerError(errText(err, 'Could not steer the riff'));
        }
      } finally {
        setSteerBusy(false);
      }
    },
    [steerText, projectId, refetchMerged],
  );

  // "view proposal →" — jump the thread to the generated proposal turn + flash it.
  const gotoProposal = useCallback((seq: number) => {
    const root = threadRef.current;
    if (!root) return;
    const el = root.querySelector(`[data-seq="${seq}"]`);
    if (el instanceof HTMLElement) {
      el.scrollIntoView({ block: 'center', behavior: 'smooth' });
      el.classList.add('bp-cite-flash');
      window.setTimeout(() => el.classList.remove('bp-cite-flash'), 1200);
    }
  }, []);

  // One riff SEGMENT block: the nested legs + pitch slips indented under their
  // trigger turn. The group-level one-line steer input renders once, on the LAST
  // segment (a steer restarts the exchange from wherever it currently ends).
  const renderRiffGroup = (block: {
    root: number;
    segment: number;
    turns: TableTurn[];
    isLast: boolean;
  }): React.ReactElement => (
    <div
      className="bp-riff-group"
      data-testid="bp-riff-group"
      data-root={block.root}
      data-segment={block.segment}
      key={`riff-${block.root}-${block.segment}`}
    >
      {block.turns.map((t) => (
        <ChatTurn
          key={turnKey(t)}
          turn={t}
          onGotoCite={onGotoCite}
          projectId={projectId}
          onProposalApplied={onProposalApplied}
          onReviseStarted={handleReviseStarted}
          onEnrichmentStarted={startEnrichmentPoll}
          onPitchTaken={handlePitchTaken}
          onPitchStalled={handlePitchStalled}
          onSteerPitch={openSteer}
          onGotoProposal={gotoProposal}
        />
      ))}
      {block.isLast && steerOpenFor === block.root && (
        <form
          className="bp-riff-steer"
          data-testid="bp-riff-steer"
          onSubmit={(e) => {
            e.preventDefault();
            void submitSteer(block.root);
          }}
        >
          <input
            className="bp-riff-steer-input"
            data-testid="bp-riff-steer-input"
            value={steerText}
            onChange={(e) => setSteerText(e.target.value)}
            placeholder="Reply to the room…"
            maxLength={2000}
            disabled={steerBusy}
            aria-label="Your turn in the riff"
            autoFocus
          />
          <button
            type="submit"
            className="bp-slip-btn bp-slip-btn--primary"
            data-testid="bp-riff-steer-send"
            // A reply can't land mid-turn (it 409s) — disable the send while a
            // turn is streaming, with the honest note below (no dead control).
            disabled={steerBusy || streaming || steerText.trim().length === 0}
          >
            Reply
          </button>
          <button
            type="button"
            className="bp-slip-btn"
            data-testid="bp-riff-steer-cancel"
            onClick={() => {
              setSteerOpenFor(null);
              setSteerText('');
              setSteerError(null);
            }}
            disabled={steerBusy}
          >
            Cancel
          </button>
          {streaming && (
            <span className="bp-riff-steer-busy" data-testid="bp-riff-steer-busy" role="status">
              {STEER_BUSY_MESSAGE}
            </span>
          )}
          {steerError && (
            <span className="bp-riff-steer-error" data-testid="bp-riff-steer-error" role="alert">
              {steerError}
            </span>
          )}
        </form>
      )}
    </div>
  );

  // Fire the letter job for a given basis and drive its stream on the SAME
  // jobId-driven path a reply uses (the job streams review deltas, then appends a
  // `letter` turn whose start/end carry kind:"letter"). A 409 ("a review/turn is
  // already running") surfaces the server's message honestly. Task 7 added the
  // `basis` arg: 'manuscript' (the default read) | 'concept' (the empty-draft
  // offer, Task 8 c1).
  const fireLetter = useCallback(
    (basis: 'manuscript' | 'concept') => {
      setLetterError(null);
      void (async () => {
        try {
          const { job_id } = await requestLetter(projectId, basis);
          if (job_id) {
            letterJobRef.current = true;
            setActiveJobId(job_id);
          }
        } catch (err) {
          // A 409 may re-attach to the running job (its structured detail carries
          // the job_id) so the writer still sees the read stream in.
          const reattach = reattachJobIdFromError(err);
          if (reattach) {
            letterJobRef.current = true;
            setActiveJobId(reattach);
            return;
          }
          setLetterError(errText(err, 'Could not ask for a read'));
        }
      })();
    },
    [projectId],
  );

  // "Ask for a read" (Phase 3 + Task 8 c1). With prose in the manuscript it fires
  // a normal manuscript read. Over an EMPTY manuscript it doesn't read nothing —
  // it looks at the concept and either OFFERS a concept read (non-empty concept)
  // or shows an honest "nothing to read yet" notice (both empty). F15: `null`/
  // `undefined` emptiness (pre-load, or the prop absent) is UNKNOWN — NOT coerced
  // to not-empty. Firing a manuscript read there would bill an opus letter over a
  // maybe-empty doc; instead we make no call and show an honest transient notice.
  const askForRead = useCallback(() => {
    setLetterError(null);
    setReadOffer(null);
    // GW3.5 (C): on the Concept tab the writer is looking AT the concept, so
    // "Ask for a read" reads the concept directly (the backend 409s an empty
    // concept honestly via letterError) — regardless of manuscript emptiness.
    if (getActiveDoc?.() === 'concept') {
      fireLetter('concept');
      return;
    }
    const empty = getManuscriptEmpty?.(); // boolean | null | undefined
    if (empty == null) {
      // Unknown (still loading, or no probe wired) — no network call, honest notice.
      setLetterError('Still loading the manuscript — try again in a moment.');
      return;
    }
    if (empty !== true) {
      fireLetter('manuscript');
      return;
    }
    void (async () => {
      try {
        const concept = await getConcept(projectId);
        const hasConcept = concept.blocks.some((b) => b.text.trim());
        setReadOffer(hasConcept ? 'offer' : 'nothing');
      } catch {
        // Sanitized — never surface a raw transport error on this quiet path.
        setLetterError("Couldn't check the concept — try again.");
      }
    })();
  }, [projectId, getManuscriptEmpty, getActiveDoc, fireLetter]);

  // Phase-3 structured verbs (Show me the fix / Continue from here / Tighten) post
  // an author turn addressed to the Writer with the selection as its quote and a
  // `request` leg — the Writer answers with a slip that streams back in.
  const postStructured = useCallback(
    (quote: Quote, opts: { mode: TableTurnRequest['mode']; text: string }) => {
      // Single-flight: a structured post while a reply/job is in play would 409.
      // Surface an honest notice instead of firing it into the void (J).
      if (streaming || activeJobId !== null || posting) {
        setStructuredBusyNote(STRUCTURED_BUSY_MESSAGE);
        return;
      }
      setStructuredBusyNote(null);
      void doSend({
        text: opts.text,
        quotes: [quote],
        addressed: 'writer',
        request: { mode: opts.mode },
      }).catch(() => {
        /* doSend already surfaces the failure (send error / re-attach); nothing to add */
      });
    },
    [streaming, activeJobId, posting, doSend],
  );

  // ---- conversation find wiring --------------------------------------------
  // Find-only over the rendered thread via the CSS Custom Highlight API (no DOM
  // mutation → no fight with the stream reducer). On OPEN we page the whole
  // thread so a match in an un-scrolled older turn is still found.
  // K7: a per-instance highlight name so the galley find and the conversation
  // find never clobber each other's CSS ::highlight() registration (both bars
  // can be open at once).
  const domFind = useDomFind(threadRef, { highlightName: 'bp-find-table' });

  // `applyOpts` distinguishes a USER-initiated apply (fresh index + scroll to the
  // first match — today's behavior) from a BACKGROUND re-apply on a turns change
  // (K2: preserve the writer's current match + viewport so a streamed reply can't
  // yank them to match 1 or fight pin-to-bottom).
  const applySearch = useCallback(
    (
      q: string,
      cs: boolean,
      ww: boolean,
      applyOpts?: { preserveIndex?: boolean; skipScroll?: boolean },
    ) => {
      const c = domFind.setQuery(q, { caseSensitive: cs, wholeWord: ww }, applyOpts);
      setSearchCount(q.length === 0 ? null : c);
    },
    [domFind],
  );

  // Mirror the live search inputs so the background re-apply effect can read the
  // CURRENT query/flags WITHOUT taking them as deps (which would make a keystroke
  // re-fire the effect — the double-search-per-keystroke this replaces).
  const searchStateRef = useRef({ query: '', caseSensitive: false, wholeWord: false });
  useEffect(() => {
    searchStateRef.current = { query: searchQuery, caseSensitive: searchCase, wholeWord: searchWord };
  }, [searchQuery, searchCase, searchWord]);

  // Page the entire transcript (existing paging) so the find covers every turn,
  // not just the ones already rendered. Honest loading + fetch-failure states.
  const pageWholeThread = useCallback(() => {
    setSearchPaging(true);
    setSearchLoadError(null);
    void (async () => {
      try {
        const all = await listAllTableTurns(projectId);
        setTurns((prev) => mergeTurns(all, prev));
      } catch (err) {
        setSearchLoadError(errText(err, 'Could not load the whole conversation'));
      } finally {
        setSearchPaging(false);
      }
    })();
  }, [projectId]);

  const openSearch = useCallback(() => {
    setSearchOpen(true);
    setSearchFocusSignal((n) => n + 1);
    pageWholeThread();
  }, [pageWholeThread]);

  const closeSearch = useCallback(() => {
    domFind.clear();
    setSearchOpen(false);
    setSearchQuery('');
    setSearchCount(null);
    setSearchLoadError(null);
  }, [domFind]);

  const onSearchQueryChange = useCallback(
    (q: string) => {
      setSearchQuery(q);
      if (!searchPaging) applySearch(q, searchCase, searchWord);
    },
    [applySearch, searchPaging, searchCase, searchWord],
  );

  // Toggles compute the next value OUTSIDE the setState updater, then apply — an
  // updater that also calls applySearch runs TWICE under StrictMode's double
  // invoke (a double search per toggle) (L).
  const onSearchToggleCase = useCallback(() => {
    const nextVal = !searchCase;
    setSearchCase(nextVal);
    if (!searchPaging) applySearch(searchQuery, nextVal, searchWord);
  }, [applySearch, searchPaging, searchQuery, searchCase, searchWord]);

  const onSearchToggleWord = useCallback(() => {
    const nextVal = !searchWord;
    setSearchWord(nextVal);
    if (!searchPaging) applySearch(searchQuery, searchCase, nextVal);
  }, [applySearch, searchPaging, searchQuery, searchCase, searchWord]);

  const onSearchNext = useCallback(() => setSearchCount(domFind.next()), [domFind]);
  const onSearchPrev = useCallback(() => setSearchCount(domFind.prev()), [domFind]);

  // BACKGROUND re-apply ONLY: the whole-thread page landing, or the transcript
  // growing while searching (a streamed reply). User query/toggle changes are
  // applied by their own handlers, so this effect no longer depends on the query
  // — a single search trigger per keystroke (L), not the handler AND this effect.
  // Preserve the writer's current match + viewport (K2): a background repaint
  // must not reset to match 1 or scroll away from where they are.
  useEffect(() => {
    if (!searchOpen || searchPaging) return;
    const { query, caseSensitive, wholeWord } = searchStateRef.current;
    if (query.length === 0) return;
    applySearch(query, caseSensitive, wholeWord, { preserveIndex: true, skipScroll: true });
  }, [searchOpen, searchPaging, turns, applySearch]);

  useImperativeHandle(
    paneRef,
    () => ({
      postStructured,
      openSearch,
      focusSearch: () => setSearchFocusSignal((n) => n + 1),
      isSearchOpen: () => searchOpen,
      watchEnrichment: startEnrichmentPoll,
    }),
    [postStructured, openSearch, searchOpen, startEnrichmentPoll],
  );

  // The failed-slip Retry re-runs the reply for the last addressed author seq.
  const retryReply = useCallback(() => {
    const seq = lastAuthorSeqRef.current;
    if (seq == null) return;
    doReply(seq);
  }, [doReply]);

  // "Refresh the table": drop stale live rows + a lost/failed state (hook reset),
  // clear the dead job, then rehydrate the durable transcript.
  const refreshTable = useCallback(() => {
    reset();
    setActiveJobId(null);
    setReattached(false);
    setStalledSeq(null);
    rehydrate();
  }, [reset, rehydrate]);

  // The composer locks ONLY during the brief in-flight POST — NOT while a reply
  // streams (streaming must not lock the composer; a line then interjects).
  const sending = posting;

  // "Ask for a read" is single-flight: a review/turn job already in play (a
  // running stream, an active job id, or an in-flight POST) disables it WITH a
  // visible reason — a second read can't jump the queue.
  const jobBusy = streaming || activeJobId !== null || posting;

  return (
    <div className="bp-table-pane">
      {searchOpen && (
        <div className="bp-search-mount bp-search-mount-table">
          <SearchBar
            query={searchQuery}
            onQueryChange={onSearchQueryChange}
            caseSensitive={searchCase}
            onToggleCase={onSearchToggleCase}
            wholeWord={searchWord}
            onToggleWholeWord={onSearchToggleWord}
            count={searchCount}
            onNext={onSearchNext}
            onPrev={onSearchPrev}
            onClose={closeSearch}
            writable={false}
            loading={searchPaging}
            loadingLabel="Searching the whole conversation…"
            error={searchLoadError}
            onRetry={pageWholeThread}
            scopeLabel="the conversation"
            tone="ink"
            focusSignal={searchFocusSignal}
          />
        </div>
      )}
      <div className="bp-thread" ref={threadRef} onScroll={onThreadScroll}>
        <div className="bp-thread-inner">
          {loading && (
            <div className="bp-table-loading" data-testid="bp-table-loading" role="status">
              <span className="bp-thread-dot" />
              <span className="bp-thread-dot" />
              <span className="bp-thread-dot" />
              <span className="bp-table-loading-label">Setting the table…</span>
            </div>
          )}

          {!loading && error && (
            <div className="bp-table-error" data-testid="bp-table-error" role="alert">
              <p className="bp-table-error-lead">The table wouldn’t load.</p>
              <p className="bp-table-error-detail">{error}</p>
              <button type="button" className="bp-table-retry" onClick={rehydrate}>
                Retry
              </button>
            </div>
          )}

          {!loading && !error && turns.length === 0 && liveExtra.length === 0 && (
            <div className="bp-empty-table" data-testid="bp-empty-table">
              <span className="bp-empty-table-big">Nothing on the table yet</span>
              <p>
                Select anything in the galley — a line, a paragraph — and bring it to
                the table. The Editor and the Writer will read it with you here.
              </p>
            </div>
          )}

          {!loading && !error && (
            <>
              {turns.map((turn) => {
                // Riff legs + pitches render INSIDE their group (indented under
                // the root), never inline in the main thread flow.
                if (turn.kind === 'riff' || turn.kind === 'riff_pitch') return null;
                // A persisted failed-leg record renders as an in-thread error
                // slip (not a normal system chat row); its Retry re-runs the
                // reply for the author seq it points at.
                const node = isErrorSystemTurn(turn) ? (
                  <div className="bp-table-slip" data-testid="bp-table-slip" role="alert">
                    <span className="bp-table-slip-mark" aria-hidden="true">!</span>
                    <div className="bp-table-slip-body">
                      <p className="bp-table-slip-lead">The reply didn’t come through.</p>
                      <p className="bp-table-slip-detail">{turn.text}</p>
                      {replyToSeq(turn) !== null && (
                        <button
                          type="button"
                          className="bp-table-retry"
                          data-testid="bp-table-slip-retry"
                          onClick={() => doReply(replyToSeq(turn) as number)}
                        >
                          Retry
                        </button>
                      )}
                    </div>
                  </div>
                ) : (
                  <ChatTurn
                    turn={turn}
                    onGotoCite={onGotoCite}
                    projectId={projectId}
                    onProposalApplied={onProposalApplied}
                    onReviseStarted={handleReviseStarted}
                    onEnrichmentStarted={startEnrichmentPoll}
                  />
                );
                // Each riff SEGMENT block renders immediately below its trigger
                // turn (the root for segment 1; the steer author turn for each
                // later segment) — so the exchange reads in causal order (K5).
                const blocks = riffBlocks.get(turn.seq);
                return (
                  <Fragment key={turnKey(turn)}>
                    {node}
                    {blocks?.map((b) => renderRiffGroup(b))}
                  </Fragment>
                );
              })}
            </>
          )}

          {/* Streaming replies live in a PERSISTENT polite live region — it is
              rendered even on an idle table (before any content mutates) so a
              reply's arrival is announced to a screen reader. The streaming row
              mutations (new row, deltas) all happen inside it. */}
          <div
            className="bp-thread-live"
            data-testid="bp-table-live"
            aria-live="polite"
            aria-label="Live reply"
          >
            {!loading && !error &&
              liveExtra.map((live) => (
                <ChatTurn
                  key={turnKey(live)}
                  turn={live}
                  onGotoCite={onGotoCite}
                  projectId={projectId}
                  onProposalApplied={onProposalApplied}
                  onReviseStarted={handleReviseStarted}
                  onEnrichmentStarted={startEnrichmentPoll}
                  // J1: a finalized LIVE pitch row is decideable too — wire the
                  // SAME pitch callbacks the persisted riff-group path passes, or
                  // its Steer/Take render dead (a no-op Steer, a Take that drops
                  // the job) after the stream settles or the connection drops.
                  onPitchTaken={handlePitchTaken}
                  onPitchStalled={handlePitchStalled}
                  onSteerPitch={openSteer}
                  onGotoProposal={gotoProposal}
                />
              ))}
          </div>

          {/* Resuming a reply adopted on mount — an honest reconnecting note. */}
          {!loading && !error && reattached && streaming && (
            <div
              className="bp-table-reattach"
              data-testid="bp-table-reattach-note"
              role="status"
            >
              A reply is still being written — reconnecting…
            </div>
          )}

          {/* Addressed turn whose reply job failed to START — inline retry. */}
          {!loading && !error && stalledSeq !== null && (
            <div className="bp-table-stalled" data-testid="bp-table-stalled" role="alert">
              <span className="bp-table-slip-mark" aria-hidden="true">!</span>
              <div className="bp-table-slip-body">
                <p className="bp-table-slip-detail">The reply couldn’t start.</p>
                <button
                  type="button"
                  className="bp-table-retry"
                  data-testid="bp-table-stalled-retry"
                  onClick={() => doReply(stalledSeq)}
                >
                  Retry
                </button>
              </div>
            </div>
          )}

          {/* In-thread error slip — an honest, recoverable failure (never dead air). */}
          {!loading && !error && (failed || connectionLost) && (
            <div className="bp-table-slip" data-testid="bp-table-slip" role="alert">
              <span className="bp-table-slip-mark" aria-hidden="true">!</span>
              {connectionLost ? (
                <div className="bp-table-slip-body">
                  <p className="bp-table-slip-lead">The connection dropped mid-reply.</p>
                  <p className="bp-table-slip-detail">
                    Your turn is safe on the table — refresh to catch up on the reply.
                  </p>
                  <button type="button" className="bp-table-retry" onClick={refreshTable}>
                    Refresh the table
                  </button>
                </div>
              ) : (
                <div className="bp-table-slip-body">
                  <p className="bp-table-slip-lead">The reply didn’t come through.</p>
                  <p className="bp-table-slip-detail">
                    {streamError ?? STREAM_FAILED_MESSAGE}
                  </p>
                  <button
                    type="button"
                    className="bp-table-retry"
                    data-testid="bp-table-slip-retry"
                    onClick={retryReply}
                  >
                    Retry
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {sendError && (
        <p className="bp-table-senderror" role="alert">
          {sendError}
        </p>
      )}

      {/* While a reply streams the composer stays unlocked, but a subtle note
          tells the writer a line will be picked up (interjected), not queued. */}
      {streaming && (
        <p className="bp-table-interject-note" data-testid="bp-table-interject-note" role="status">
          The table is mid-reply — your line will be picked up.
        </p>
      )}

      {/* A structured verb fired while busy — an honest notice, never a silent
          vanish. Gated on jobBusy so it clears itself when the table frees up
          (no setState-in-effect needed). */}
      {structuredBusyNote && jobBusy && (
        <p
          className="bp-table-structured-busy"
          data-testid="bp-table-structured-busy"
          role="status"
        >
          {structuredBusyNote}
        </p>
      )}

      {/* "Ask for a read": hand the whole draft to the Editor for a full letter.
          While a review/turn job is already running it is DISABLED WITH A VISIBLE
          REASON (title + aria + the note below) — honest, never a hidden control. */}
      <div className="bp-table-askread" data-testid="bp-table-askread">
        <button
          type="button"
          className="bp-table-askread-btn"
          data-testid="bp-table-askread-btn"
          disabled={jobBusy}
          title={jobBusy ? ASK_READ_BUSY_REASON : 'Ask the Editor for a full read'}
          aria-label={jobBusy ? `Ask for a read — ${ASK_READ_BUSY_REASON}` : 'Ask for a read'}
          onClick={askForRead}
        >
          <span className="bp-table-askread-mark" aria-hidden="true">✉</span>
          Ask for a read
        </button>
        {/* The persona selector sits to the RIGHT of "Ask for a read" (UAT 3);
            it governs who the composer's next turn is addressed to. */}
        <PersonaSegment
          addressed={addressed}
          onChange={setAddressed}
          className="bp-askread-persona"
        />
        {/* Clear the conversation (GW3.6 slice 3). Only rendered when there IS a
            conversation (no dead control); disabled while a job is in flight. */}
        {turns.length > 0 && !confirmingClear && (
          <button
            type="button"
            className="bp-table-clear-btn"
            data-testid="bp-table-clear-btn"
            disabled={jobBusy || clearing}
            title={jobBusy ? ASK_READ_BUSY_REASON : 'Clear the conversation'}
            onClick={() => {
              setClearError(null);
              setConfirmingClear(true);
            }}
          >
            Clear
          </button>
        )}
        {confirmingClear && (
          <div
            className="bp-clear-confirm"
            data-testid="bp-clear-confirm"
            role="group"
            aria-label="Clear the conversation"
          >
            <p className="bp-clear-confirm-lead">
              Clear the conversation? This permanently deletes the back-and-forth on
              the table — your manuscript, canon, and the trace log are untouched.
            </p>
            <div className="bp-clear-confirm-actions">
              <button
                type="button"
                className="bp-clear-confirm-yes"
                data-testid="bp-clear-confirm-yes"
                disabled={clearing}
                onClick={handleClear}
              >
                {clearing ? 'Clearing…' : 'Clear conversation'}
              </button>
              <button
                type="button"
                className="bp-clear-confirm-no"
                data-testid="bp-clear-confirm-no"
                disabled={clearing}
                onClick={() => setConfirmingClear(false)}
              >
                Cancel
              </button>
            </div>
            {clearError && (
              <p className="bp-clear-confirm-error" role="alert">{clearError}</p>
            )}
          </div>
        )}
        {jobBusy && (
          <span className="bp-table-askread-reason" data-testid="bp-table-askread-reason">
            {ASK_READ_BUSY_REASON}
          </span>
        )}
        {letterError && (
          <span className="bp-table-askread-error" data-testid="bp-table-askread-error" role="alert">
            {letterError}
          </span>
        )}
        {/* Task 8 c1: an empty manuscript doesn't read nothing — it offers the
            concept read, or (both empty) says so honestly. A calm inline card, no
            dead controls; both paths dismiss it. */}
        {readOffer === 'offer' && (
          <div className="bp-read-offer" data-testid="bp-read-offer" role="group" aria-label="Read the concept instead">
            <p className="bp-read-offer-lead">No manuscript yet — read your concept instead?</p>
            <div className="bp-read-offer-actions">
              <button
                type="button"
                className="bp-read-offer-confirm"
                data-testid="bp-read-offer-confirm"
                onClick={() => {
                  setReadOffer(null);
                  fireLetter('concept');
                }}
              >
                Read the concept
              </button>
              <button
                type="button"
                className="bp-read-offer-cancel"
                data-testid="bp-read-offer-cancel"
                onClick={() => setReadOffer(null)}
              >
                Cancel
              </button>
            </div>
          </div>
        )}
        {readOffer === 'nothing' && (
          <p className="bp-read-nothing" data-testid="bp-read-nothing" role="status">
            Nothing to read yet — write a little concept or manuscript first.
          </p>
        )}
      </div>

      <Composer
        ref={composerRef}
        quotes={quotes}
        onRemoveQuote={onRemoveQuote}
        sending={sending}
        addressed={addressed}
        onAddressedChange={setAddressed}
        onSend={handleSend}
        flashIndex={flashIndex}
        flashSignal={flashSignal}
      />
    </div>
  );
}
