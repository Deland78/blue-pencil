/**
 * RulesPanel (Phase 5, Task V8, DM2) — the calibration-rule list rendered fresh
 * in the bp- design, with the NEW per-rule lifetime counters + retire hint
 * layered on via GET /studio/rules/counters. CRUD endpoints are reused (mocked
 * here — no network).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import { RulesPanel } from '../RulesPanel';
import type { CalibrationRule, RuleCounter } from '../../workspace/api';

vi.mock('../../workspace/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../workspace/api')>();
  return {
    ...actual,
    getRuleCounters: vi.fn(),
    listCalibrationRules: vi.fn(),
    createCalibrationRule: vi.fn(),
    deleteCalibrationRule: vi.fn(),
    listCalibrationExamples: vi.fn(),
    createCalibrationExample: vi.fn(),
    deleteCalibrationExample: vi.fn(),
  };
});

import * as api from '../../workspace/api';

function makeRule(over: Partial<CalibrationRule> = {}): CalibrationRule {
  return {
    _id: 'rule_1',
    rule: 'Cut adverbs that prop up weak verbs.',
    dimension: 'craft',
    rule_type: 'positive_guidance',
    penalty_points: null,
    scope: { level: 'universal' },
    examples: [],
    active: true,
    ...over,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.listCalibrationExamples).mockResolvedValue([]);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('RulesPanel', () => {
  it('rules_panel_shows_fired_dismissed_counters', async () => {
    vi.mocked(api.listCalibrationRules).mockResolvedValue([makeRule({ _id: 'rule_1' })]);
    const counters: Record<string, RuleCounter> = {
      rule_1: { fired: 47, dismissed: 3, retire_hint: true },
    };
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters });

    render(<RulesPanel />);

    // The rule renders with the paired lifetime counters (dismissed M · fired N).
    const row = await screen.findByTestId('bp-rule-row-rule_1');
    expect(within(row).getByText(/dismissed 3/i)).toBeInTheDocument();
    expect(within(row).getByText(/fired 47/i)).toBeInTheDocument();
    // The counters were fetched for exactly the listed rule id.
    await waitFor(() => expect(api.getRuleCounters).toHaveBeenCalledWith(['rule_1']));
  });

  it('filters both lists by dimension and clears with "all"', async () => {
    vi.mocked(api.listCalibrationRules).mockResolvedValue([makeRule()]);
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });

    render(<RulesPanel />);
    await screen.findByTestId('bp-rule-row-rule_1');

    // initial load carries no dimension
    expect(api.listCalibrationRules).toHaveBeenLastCalledWith(undefined);
    expect(api.listCalibrationExamples).toHaveBeenLastCalledWith(undefined);

    // (the panel briefly shows its loading skeleton on a filter re-fetch, which
    // remounts the select — re-query it each time rather than caching the node.)
    fireEvent.change(screen.getByTestId('bp-rules-dim-filter'), {
      target: { value: 'structure_tension' },
    });
    await waitFor(() => {
      expect(api.listCalibrationRules).toHaveBeenLastCalledWith('structure_tension');
      expect(api.listCalibrationExamples).toHaveBeenLastCalledWith('structure_tension');
    });
    // wait for the list to come back so the select is mounted again
    await screen.findByTestId('bp-rules-dim-filter');

    // "All dimensions" clears the filter
    fireEvent.change(screen.getByTestId('bp-rules-dim-filter'), {
      target: { value: '' },
    });
    await waitFor(() => {
      expect(api.listCalibrationRules).toHaveBeenLastCalledWith(undefined);
      expect(api.listCalibrationExamples).toHaveBeenLastCalledWith(undefined);
    });
  });

  it('retire_hint_at_three_dismissals', async () => {
    vi.mocked(api.listCalibrationRules).mockResolvedValue([
      makeRule({ _id: 'annoying', rule: 'This one keeps getting waved off.' }),
      makeRule({ _id: 'calm', rule: 'This one is fine.' }),
    ]);
    vi.mocked(api.getRuleCounters).mockResolvedValue({
      counters: {
        annoying: { fired: 10, dismissed: 3, retire_hint: true },
        calm: { fired: 10, dismissed: 1, retire_hint: false },
      },
    });

    render(<RulesPanel />);

    const annoying = await screen.findByTestId('bp-rule-row-annoying');
    // The quiet "retire?" hint chip renders at ≥3 lifetime dismissals.
    expect(within(annoying).getByTestId('bp-retire-hint')).toBeInTheDocument();

    // The calm rule (1 dismissal) shows NO retire hint.
    const calm = screen.getByTestId('bp-rule-row-calm');
    expect(within(calm).queryByTestId('bp-retire-hint')).toBeNull();
  });

  it('rules_list_shows_a_hard_constraint_badge_on_flagged_rules', async () => {
    vi.mocked(api.listCalibrationRules).mockResolvedValue([
      makeRule({ _id: 'strict', rule: 'Never break the fourth wall.', hard_constraint: true }),
      makeRule({ _id: 'soft', rule: 'Prefer active voice.', hard_constraint: false }),
    ]);
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });

    render(<RulesPanel />);

    const strict = await screen.findByTestId('bp-rule-row-strict');
    // The badge carries a text label (not hue alone) — colourblind-safe.
    const badge = within(strict).getByTestId('bp-rule-hard');
    expect(badge).toHaveTextContent(/hard constraint/i);

    // A rule without the flag shows no badge.
    const soft = screen.getByTestId('bp-rule-row-soft');
    expect(within(soft).queryByTestId('bp-rule-hard')).toBeNull();
  });

  it('hard_constraint_checkbox_renders_and_submits_in_payload', async () => {
    vi.mocked(api.listCalibrationRules).mockResolvedValue([]);
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });
    vi.mocked(api.createCalibrationRule).mockResolvedValue(makeRule());

    render(<RulesPanel />);
    // Wait for the panel to finish loading, then open the add-rule form.
    fireEvent.click(await screen.findByTestId('bp-rules-add-toggle'));
    const form = await screen.findByTestId('bp-rule-form');

    // The checkbox renders with its plain-language label.
    const checkbox = within(form).getByLabelText(/hard constraint — enforced at draft time/i);
    expect(checkbox).toBeInTheDocument();
    expect((checkbox as HTMLInputElement).checked).toBe(false);

    // Fill the required rule text and tick the box.
    fireEvent.change(within(form).getByLabelText('Rule text'), {
      target: { value: 'Never use em-dashes.' },
    });
    fireEvent.click(checkbox);
    expect((checkbox as HTMLInputElement).checked).toBe(true);

    fireEvent.click(within(form).getByRole('button', { name: /add rule/i }));

    // The create payload carries hard_constraint: true.
    await waitFor(() => expect(api.createCalibrationRule).toHaveBeenCalled());
    const body = vi.mocked(api.createCalibrationRule).mock.calls[0][0];
    expect(body.hard_constraint).toBe(true);
  });

  it('hard_constraint_defaults_false_in_payload', async () => {
    vi.mocked(api.listCalibrationRules).mockResolvedValue([]);
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });
    vi.mocked(api.createCalibrationRule).mockResolvedValue(makeRule());

    render(<RulesPanel />);
    fireEvent.click(await screen.findByTestId('bp-rules-add-toggle'));
    const form = await screen.findByTestId('bp-rule-form');
    fireEvent.change(within(form).getByLabelText('Rule text'), {
      target: { value: 'A plain positive rule.' },
    });
    fireEvent.click(within(form).getByRole('button', { name: /add rule/i }));

    await waitFor(() => expect(api.createCalibrationRule).toHaveBeenCalled());
    const body = vi.mocked(api.createCalibrationRule).mock.calls[0][0];
    expect(body.hard_constraint).toBe(false);
  });

  // ---- FIX I: the error view must keep the dimension filter reachable ----

  it('keeps the dimension filter reachable when the rules and examples fetch fails', async () => {
    vi.mocked(api.listCalibrationRules).mockRejectedValue(new Error('boom'));
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });

    render(<RulesPanel />);

    const errorBlock = await screen.findByTestId('bp-rules-error');
    expect(errorBlock).toHaveTextContent(/couldn't load/i);

    // Previously the error branch early-returned the WHOLE panel with no
    // dimension filter, trapping the user on a failing dimension. The filter
    // must still be present and reachable from the error state.
    expect(screen.getByTestId('bp-rules-dim-filter')).toBeInTheDocument();
  });

  it('recovers from the error state by switching the dimension filter', async () => {
    vi.mocked(api.listCalibrationRules)
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce([makeRule({ _id: 'recovered' })]);
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });

    render(<RulesPanel />);
    await screen.findByTestId('bp-rules-error');

    // Selecting a different dimension from the error state re-derives `load`
    // (it depends on dimFilter) and triggers a fresh fetch.
    fireEvent.change(screen.getByTestId('bp-rules-dim-filter'), {
      target: { value: 'craft' },
    });

    await waitFor(() => expect(api.listCalibrationRules).toHaveBeenLastCalledWith('craft'));
    await screen.findByTestId('bp-rule-row-recovered');
    expect(screen.queryByTestId('bp-rules-error')).toBeNull();
  });

  // ---- FIX H: latest-wins race guard on load()/refresh() ----

  it('a stale, slow-resolving load does not clobber a newer load\'s rows', async () => {
    const resolvers: Array<(rows: CalibrationRule[]) => void> = [];
    vi.mocked(api.listCalibrationRules).mockImplementation(
      () =>
        new Promise<CalibrationRule[]>((resolve) => {
          resolvers.push(resolve);
        }),
    );
    vi.mocked(api.getRuleCounters).mockResolvedValue({ counters: {} });

    render(<RulesPanel />);

    // Initial mount load (dimFilter === '') fires immediately.
    await waitFor(() => expect(api.listCalibrationRules).toHaveBeenCalledTimes(1));

    // Change the dimension before the first call resolves — a second, newer
    // load is issued while the first is still pending.
    fireEvent.change(screen.getByTestId('bp-rules-dim-filter'), {
      target: { value: 'craft' },
    });
    await waitFor(() => expect(api.listCalibrationRules).toHaveBeenCalledTimes(2));

    // Resolve the newer (second) call first.
    resolvers[1]([makeRule({ _id: 'craft_rule', rule: 'Craft rule (latest).' })]);
    await screen.findByTestId('bp-rule-row-craft_rule');

    // Now resolve the stale (first) call late — it must NOT overwrite the
    // rows from the newer call that already landed.
    resolvers[0]([makeRule({ _id: 'stale_rule', rule: 'Stale rule.' })]);
    await new Promise((r) => setTimeout(r, 0));

    expect(screen.getByTestId('bp-rule-row-craft_rule')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-rule-row-stale_rule')).toBeNull();
  });
});
