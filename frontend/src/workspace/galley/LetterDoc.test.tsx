/**
 * LetterDoc (GW3 Phase 1, Task 5) — the editor's letter on paper.
 * Real data (a review's letter_md + scorecard + issues) → greeting, prose,
 * score rows, "the plan", sign-off; each row a stable data-pid. Plus the
 * empty / loading / error states.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { LetterDoc } from './LetterDoc';
import { listCalibrationRules } from '../api';
import type { CalibrationRule, ReviewDetail, ScoreEntry } from '../api';

// LetterDoc now fetches the active rule list ONCE (only when a dimension carries
// rule_ids) to hover-label its scorecard "rules that fired" chips. Partial-mock
// so every other export stays real; default the fetch to empty so no existing
// test regresses (the base fixture's scorecards carry no rule_ids → no fetch).
vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return { ...actual, listCalibrationRules: vi.fn() };
});

function review(over: Partial<ReviewDetail> = {}): ReviewDetail {
  return {
    id: 'r1',
    project_id: 'p1',
    version_number: 3,
    depth: 'standard',
    persona: 'The Editor',
    letter_md: 'You have a real story here.\n\nBut you keep explaining beats you already dramatized.',
    scorecard: [
      { dimension: 'structure_tension', score: 8, anchor_sentence: 'a', move_up: 'Cut the throat-clearing.', rule_ids: [] },
      { dimension: 'character_agency', score: 7, anchor_sentence: 'b', move_up: 'Let her choose.', rule_ids: [] },
    ],
    status: 'complete',
    job_id: 'j1',
    created_at: '2026-07-11T10:00:00.000Z',
    anchored: [
      { id: 'i1', review_id: 'r1', project_id: 'p1', severity: 'must', dimension: 'craft', summary: 'Fix the eye-metaphor.', quote: 'q', rule_ids: [], state: 'open', thread: [] },
    ],
    general_notes: [
      { id: 'i2', review_id: 'r1', project_id: 'p1', severity: 'should', dimension: 'voice', summary: 'Trust the cold.', quote: 'q', rule_ids: [], state: 'open', thread: [] },
    ],
    ...over,
  };
}

// A review whose scorecard is exactly the given rows (issues cleared so the plan
// stays out of the way). Fills the ScoreEntry fields the chip tests don't set.
function reviewWithScorecard(
  rows: Array<Pick<ScoreEntry, 'dimension' | 'score' | 'rule_ids'>>,
): ReviewDetail {
  return review({
    scorecard: rows.map((r) => ({ anchor_sentence: '', move_up: '', ...r })),
    anchored: [],
    general_notes: [],
  });
}

describe('LetterDoc', () => {
  beforeEach(() => {
    vi.mocked(listCalibrationRules).mockReset();
    vi.mocked(listCalibrationRules).mockResolvedValue([]);
  });

  it('reads like a letter: greeting, prose, score rows, the plan, sign-off — each with a data-pid', () => {
    const { container } = render(<LetterDoc review={review()} loading={false} error={null} />);
    // greeting + prose — pids are review-qualified (lt-{review_id}-…)
    expect(container.querySelector('[data-pid="lt-r1-greet"]')).toHaveTextContent(/dear writer/i);
    expect(container.querySelector('[data-pid="lt-r1-open-0"]')).toHaveTextContent(/real story/i);
    expect(container.querySelector('[data-pid="lt-r1-open-1"]')).toHaveTextContent(/dramatized/i);
    // score rows keyed by dimension, big numerals present
    const s0 = container.querySelector('[data-pid="score-structure_tension"]');
    expect(s0).toHaveTextContent('8');
    expect(s0).toHaveTextContent(/Structure Tension/);
    expect(s0).toHaveTextContent(/Cut the throat-clearing/);
    // the plan — issues by severity, each its own data-pid, severity as a WORD
    const plan1 = container.querySelector('[data-pid="plan-i1"]');
    expect(plan1).toHaveTextContent(/must/i);
    expect(plan1).toHaveTextContent(/eye-metaphor/i);
    expect(container.querySelector('[data-pid="plan-i2"]')).toHaveTextContent(/should/i);
    // sign-off
    expect(container.querySelector('[data-pid="lt-r1-sign"]')).toHaveTextContent(/The Editor/);
    // data-doc marks the source doc
    expect(container.querySelector('[data-pid="lt-r1-open-0"]')).toHaveAttribute('data-doc', 'letter');
  });

  it('header shows "Manuscript V{n}" with a real date and time (#6)', () => {
    const { container } = render(
      <LetterDoc
        review={review({ version_number: 4, created_at: '2026-07-11T09:41:00.000Z' })}
        loading={false}
        error={null}
      />,
    );
    const kicker = container.querySelector('.bp-kicker');
    expect(kicker).toHaveTextContent('Manuscript V4');
    expect(kicker?.textContent).not.toMatch(/·\s*v4\b/); // not the bare lowercase "v4"
    expect(kicker?.textContent).toMatch(/\d{1,2}:\d{2}/); // a time of day is shown
    expect(kicker?.textContent).not.toMatch(/Invalid Date/);
  });

  it('header omits the date/time clause when created_at is missing (no "Invalid Date")', () => {
    const { container } = render(
      <LetterDoc
        review={review({ version_number: 2, created_at: undefined })}
        loading={false}
        error={null}
      />,
    );
    const kicker = container.querySelector('.bp-kicker');
    expect(kicker).toHaveTextContent('Manuscript V2');
    expect(kicker?.textContent).not.toMatch(/Invalid Date/);
    expect(kicker?.textContent).not.toMatch(/\d{1,2}:\d{2}/);
  });

  it('labels a concept read "Concept read", never "Manuscript V…" (Task 8 c1)', () => {
    const { container } = render(
      <LetterDoc
        review={review({ basis: 'concept', version_number: null })}
        loading={false}
        error={null}
      />,
    );
    const kicker = container.querySelector('.bp-kicker');
    expect(kicker).toHaveTextContent(/Concept read/);
    expect(kicker?.textContent).not.toMatch(/Manuscript V/);
  });

  it('renders letter_md as light markdown — headings and emphasis, never raw syntax', () => {
    const md =
      '# Editorial Letter — *The Gradient* (Chapter 1)\n\nDear writer,\n\n## The overall read\n\nYou have **bones** and *nerve* here.';
    const { container } = render(
      <LetterDoc review={review({ letter_md: md })} loading={false} error={null} />,
    );
    const text = container.textContent ?? '';
    // No raw markdown syntax leaks into the rendered letter:
    expect(text).not.toMatch(/[#*]/);
    // Headings become real heading elements with the letter heading class:
    const headings = container.querySelectorAll('.bp-letter-h');
    expect(headings.length).toBe(2);
    expect(headings[0].textContent).toContain('Editorial Letter — The Gradient (Chapter 1)');
    // Emphasis becomes real strong/em nodes:
    expect(container.querySelector('strong')?.textContent).toBe('bones');
    const emTexts = [...container.querySelectorAll('em')].map((e) => e.textContent);
    expect(emTexts).toContain('The Gradient'); // heading emphasis
    expect(emTexts).toContain('nerve'); // body emphasis
    // The md brings its own "Dear writer," — the hardcoded greeting must not double it:
    expect(text.match(/Dear writer,/g)?.length).toBe(1);
    // Every rendered block still carries a stable pid for selection:
    for (const el of container.querySelectorAll('.bp-letter-h, .bp-letter-open')) {
      expect(el.getAttribute('data-pid')).toBeTruthy();
      expect(el.getAttribute('data-doc')).toBe('letter');
    }
  });

  it('the plan lists ONLY open issues — dismissed/applied never resurrect', () => {
    const r = review({
      anchored: [
        { id: 'i1', review_id: 'r1', project_id: 'p1', severity: 'must', dimension: 'craft', summary: 'OPEN eye-metaphor.', quote: 'q', rule_ids: [], state: 'open', thread: [] },
        { id: 'i2', review_id: 'r1', project_id: 'p1', severity: 'must', dimension: 'craft', summary: 'DISMISSED already.', quote: 'q', rule_ids: [], state: 'dismissed', thread: [] },
      ],
      general_notes: [
        { id: 'i3', review_id: 'r1', project_id: 'p1', severity: 'should', dimension: 'voice', summary: 'APPLIED fix.', quote: 'q', rule_ids: [], state: 'applied', thread: [] },
      ],
    });
    const { container } = render(<LetterDoc review={r} loading={false} error={null} />);
    expect(container.querySelector('[data-pid="plan-i1"]')).toHaveTextContent(/OPEN eye-metaphor/);
    // The dismissed + applied issues are gone from the plan entirely.
    expect(container.querySelector('[data-pid="plan-i2"]')).toBeNull();
    expect(container.querySelector('[data-pid="plan-i3"]')).toBeNull();
    expect(container.textContent).not.toContain('DISMISSED already');
    expect(container.textContent).not.toContain('APPLIED fix');
  });

  it('splits a heading + prose block: the prose is its own paragraph, not swallowed by the heading', () => {
    const md = '## The overall read\nYou have bones and nerve here.';
    const { container } = render(
      <LetterDoc review={review({ letter_md: md })} loading={false} error={null} />,
    );
    const headings = container.querySelectorAll('.bp-letter-h');
    expect(headings.length).toBe(1);
    // The heading holds ONLY the heading text — the prose did not fold into it.
    expect(headings[0].textContent).toBe('The overall read');
    expect(headings[0].textContent).not.toMatch(/bones/);
    // The prose landed as its own paragraph.
    const paras = [...container.querySelectorAll('.bp-letter-open')].map((p) => p.textContent);
    expect(paras).toContain('You have bones and nerve here.');
  });

  it('shows the empty state — honest about WHEN a letter arrives (no fictional table action)', () => {
    render(<LetterDoc review={null} loading={false} error={null} />);
    const empty = screen.getByTestId('bp-letter-empty');
    expect(empty).toHaveTextContent(/later update/i);
    // Must NOT promise a table action that doesn't exist yet.
    expect(empty.textContent).not.toMatch(/ask.*at the table/i);
  });

  it('shows a loading state', () => {
    render(<LetterDoc review={null} loading error={null} />);
    expect(screen.getByTestId('bp-letter-loading')).toBeInTheDocument();
  });

  it('shows an honest error state with a Retry wired to the refetch', () => {
    const onRetry = vi.fn();
    render(<LetterDoc review={null} loading={false} error="Server fell over" onRetry={onRetry} />);
    expect(screen.getByTestId('bp-letter-error')).toHaveTextContent(/Server fell over/);
    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('renders per-dimension rule chips with the rule text on hover; a deleted rule degrades to id-only', async () => {
    vi.mocked(listCalibrationRules).mockResolvedValue([
      {
        _id: 'a1b2c3',
        rule: 'Deduct 1 point for filter verbs.',
        dimension: 'voice_originality',
        rule_type: 'deduction',
        scope: { level: 'universal' },
        examples: [],
        active: true,
      } as CalibrationRule,
    ]);
    const r = reviewWithScorecard([
      { dimension: 'voice', score: 6, rule_ids: ['a1b2c3', 'gone99'] },
      { dimension: 'pacing', score: 7, rule_ids: [] },
    ]);
    render(<LetterDoc review={r} loading={false} error={null} />);

    const chip = await screen.findByText('a1b2c3');
    expect(chip).toHaveAttribute('title', 'Deduct 1 point for filter verbs.');
    // A rule absent from the active list degrades to the id itself — never an
    // empty hover, never a crash.
    expect(screen.getByText('gone99')).toHaveAttribute('title', 'gone99');
    // ONE fetch of the whole list, not N per-id lookups.
    expect(listCalibrationRules).toHaveBeenCalledTimes(1);
    // A dimension with no rule_ids grows no chips.
    const pacingRow = screen.getByText('Pacing').closest('.bp-score-row')!;
    expect(within(pacingRow).queryByTestId('bp-rule-chip')).toBeNull();
  });

  it('truncates a long id to its LAST 6 chars, full id in the title', async () => {
    const longId = 'abcdef0123456789abcdef01'; // 24 hex — last 6 are "cdef01"
    // The rule is NOT in the active list, so the hover carries the FULL id (its
    // only complete disambiguator) while the chip shows just the suffix.
    vi.mocked(listCalibrationRules).mockResolvedValue([]);
    render(
      <LetterDoc
        review={reviewWithScorecard([{ dimension: 'voice', score: 5, rule_ids: [longId] }])}
        loading={false}
        error={null}
      />,
    );
    const chip = await screen.findByTestId('bp-rule-chip');
    expect(chip).toHaveTextContent('cdef01');
    expect(chip).toHaveAttribute('title', longId);
  });

  it('a rules-fetch failure degrades silently to id-only chips (no raw error)', async () => {
    vi.mocked(listCalibrationRules).mockRejectedValue(new Error('boom'));
    render(
      <LetterDoc
        review={reviewWithScorecard([{ dimension: 'voice', score: 6, rule_ids: ['a1b2c3'] }])}
        loading={false}
        error={null}
      />,
    );
    expect(await screen.findByText('a1b2c3')).toHaveAttribute('title', 'a1b2c3');
  });

  it('does not fetch at all when no dimension carries rule_ids', async () => {
    render(
      <LetterDoc
        review={reviewWithScorecard([{ dimension: 'voice', score: 6, rule_ids: [] }])}
        loading={false}
        error={null}
      />,
    );
    // Let any mount effect settle, then confirm no fetch fired.
    await Promise.resolve();
    expect(listCalibrationRules).not.toHaveBeenCalled();
  });
});
