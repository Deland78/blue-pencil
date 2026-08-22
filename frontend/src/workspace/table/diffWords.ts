/**
 * diffWords (GW3 Phase 3, "The Slips", Task 6).
 *
 * A word-level before/after diff for a span proposal's paper slip. Ported from
 * the prototype's `wordDiff` (prototype-chat/table-read-demo.html): split each
 * side on whitespace RUNS (kept as tokens, so spacing round-trips), skip the
 * common leading word run, skip the common trailing word run, and what remains
 * in the middle is the deletion (from `before`) and the addition (from `after`).
 *
 * The four slices reassemble losslessly: `pre + del + suf === before` and
 * `pre + add + suf === after`. A pure edit (no shared words) collapses to a
 * whole-string del→add. Whitespace is preserved because the separators are their
 * own tokens in the split, so `.join('')` re-emits them verbatim.
 */
export interface WordDiff {
  /** The shared leading run (rendered as plain, unchanged text). */
  pre: string;
  /** The removed middle run (struck through — came out of `before`). */
  del: string;
  /** The inserted middle run (blue-pencil — went into `after`). */
  add: string;
  /** The shared trailing run (rendered as plain, unchanged text). */
  suf: string;
}

/**
 * Word-level diff of `before` → `after`. Splitting on `/(\s+)/` keeps whitespace
 * runs as their own tokens so the reassembled slices preserve the original
 * spacing exactly (a whitespace-only change still surfaces as a del/add pair).
 */
export function diffWords(before: string, after: string): WordDiff {
  const aw = before.split(/(\s+)/);
  const bw = after.split(/(\s+)/);
  // Longest common PREFIX of word tokens.
  let s = 0;
  while (s < aw.length && s < bw.length && aw[s] === bw[s]) s += 1;
  // Longest common SUFFIX of word tokens, not overlapping the prefix.
  let ea = aw.length - 1;
  let eb = bw.length - 1;
  while (ea >= s && eb >= s && aw[ea] === bw[eb]) {
    ea -= 1;
    eb -= 1;
  }
  return {
    pre: aw.slice(0, s).join(''),
    del: aw.slice(s, ea + 1).join(''),
    add: bw.slice(s, eb + 1).join(''),
    suf: aw.slice(ea + 1).join(''),
  };
}
