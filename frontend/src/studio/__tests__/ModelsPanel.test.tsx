/**
 * ModelsPanel (Phase 5, Task V8, DM3) — per-workflow model routing. Editable
 * rows offer ONLY the three aliases (no invalid option); managed rows render
 * read-only with no dropdown; save round-trips PUT /studio/models and locks
 * while in flight (no double-fire).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { ModelsPanel, workflowDisplayName } from '../ModelsPanel';
import type { StudioModels } from '../../workspace/api';

vi.mock('../../workspace/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../workspace/api')>();
  return {
    ...actual,
    getStudioModels: vi.fn(),
    putStudioModels: vi.fn(),
    resetStudioModel: vi.fn(),
  };
});

import * as api from '../../workspace/api';

function makeModels(over: Partial<StudioModels> = {}): StudioModels {
  return {
    routes: {
      'review.letter': { model: 'opus', effort: 'high', is_override: false },
      'review.comments': { model: 'sonnet', effort: 'high', is_override: false },
    },
    managed: [
      { workflow: 'continuity.verify', description: 'haiku-low → sonnet-high escalation, managed by the continuity gate' },
      { workflow: 'canon.extraction', description: 'sonnet-high, managed by the extraction pipeline' },
    ],
    ...over,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('ModelsPanel', () => {
  it('models_panel_edits_route_and_saves', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(makeModels());
    vi.mocked(api.putStudioModels).mockResolvedValue(
      makeModels({
        routes: {
          'review.letter': { model: 'opus', effort: 'high', is_override: false },
          'review.comments': { model: 'haiku', effort: null, is_override: true },
        },
      }),
    );

    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-review.comments');

    // Change the model to haiku and save — haiku carries NO effort (Binding 7).
    const modelSelect = within(row).getByTestId('bp-model-select-review.comments');
    fireEvent.change(modelSelect, { target: { value: 'haiku' } });
    fireEvent.click(within(row).getByTestId('bp-model-save-review.comments'));

    await waitFor(() =>
      expect(api.putStudioModels).toHaveBeenCalledWith({
        'review.comments': { model: 'haiku', effort: null },
      }),
    );
    // The refreshed payload marks the row overridden.
    expect(await within(screen.getByTestId('bp-model-row-review.comments')).findByTestId('bp-model-override')).toBeInTheDocument();
  });

  it('offers fable + xhigh, and saves a fable@xhigh route', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(makeModels());
    vi.mocked(api.putStudioModels).mockResolvedValue(makeModels());

    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-review.letter');

    const modelSel = within(row).getByTestId('bp-model-select-review.letter') as HTMLSelectElement;
    expect(Array.from(modelSel.options).map((o) => o.value)).toEqual([
      'opus', 'sonnet', 'haiku', 'fable',
    ]);
    const effortSel = within(row).getByTestId('bp-model-effort-review.letter') as HTMLSelectElement;
    expect(Array.from(effortSel.options).map((o) => o.value)).toContain('xhigh');

    fireEvent.change(modelSel, { target: { value: 'fable' } });
    fireEvent.change(effortSel, { target: { value: 'xhigh' } });
    fireEvent.click(within(row).getByTestId('bp-model-save-review.letter'));

    await waitFor(() =>
      expect(api.putStudioModels).toHaveBeenCalledWith({
        'review.letter': { model: 'fable', effort: 'xhigh' },
      }),
    );
  });

  it('haiku disables the effort control and the PUT omits effort (null)', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(makeModels());
    vi.mocked(api.putStudioModels).mockResolvedValue(makeModels());

    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-review.letter');
    const effortSel = within(row).getByTestId('bp-model-effort-review.letter') as HTMLSelectElement;
    expect(effortSel).not.toBeDisabled(); // opus route → effort enabled

    fireEvent.change(within(row).getByTestId('bp-model-select-review.letter'), {
      target: { value: 'haiku' },
    });
    expect(effortSel).toBeDisabled(); // haiku → effort control disabled

    fireEvent.click(within(row).getByTestId('bp-model-save-review.letter'));
    await waitFor(() =>
      expect(api.putStudioModels).toHaveBeenCalledWith({
        'review.letter': { model: 'haiku', effort: null },
      }),
    );
  });

  it('a haiku route renders with a disabled effort control', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(
      makeModels({
        routes: {
          'voice.digest': { model: 'haiku', effort: null, is_override: false },
        },
      }),
    );
    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-voice.digest');
    expect(within(row).getByTestId('bp-model-effort-voice.digest')).toBeDisabled();
  });

  it('models_panel_disables_while_saving', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(makeModels());
    // A save that never resolves — the control must lock so a second click can't
    // fire a second PUT.
    vi.mocked(api.putStudioModels).mockImplementation(() => new Promise(() => {}));

    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-review.comments');
    fireEvent.change(within(row).getByTestId('bp-model-select-review.comments'), {
      target: { value: 'haiku' },
    });
    const saveBtn = within(row).getByTestId('bp-model-save-review.comments');
    fireEvent.click(saveBtn);
    fireEvent.click(saveBtn); // second click lands before the PUT resolves

    await waitFor(() => expect(saveBtn).toBeDisabled());
    await Promise.resolve();
    expect(api.putStudioModels).toHaveBeenCalledTimes(1);
  });

  it('invalid_option_not_offered', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(makeModels());
    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-review.comments');
    const modelSelect = within(row).getByTestId('bp-model-select-review.comments') as HTMLSelectElement;

    const values = Array.from(modelSelect.options).map((o) => o.value);
    // Only the storable aliases are ever offered — no dead/invalid value.
    expect(values).toEqual(['opus', 'sonnet', 'haiku', 'fable']);
  });

  it('managed_rows_render_read_only_no_dropdown', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(makeModels());
    render(<ModelsPanel />);
    const managed = await screen.findByTestId('bp-managed-row-continuity.verify');

    // Its policy description is shown…
    expect(within(managed).getByText(/managed by the continuity gate/i)).toBeInTheDocument();
    // …but it is NOT a control: no dropdown, no save.
    expect(within(managed).queryByRole('combobox')).toBeNull();
    expect(within(managed).queryByRole('button')).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// b2 — role-suffixed step name (dot-segment compare, never substring)
// ---------------------------------------------------------------------------
describe('workflowDisplayName (b2 — dot-segment compare, never substring)', () => {
  it('appends the role only when the trailing segment is not already the role', () => {
    expect(workflowDisplayName('review.letter', 'editor')).toBe('review.letter.editor');
    expect(workflowDisplayName('story.expand', 'writer')).toBe('story.expand.writer');
    expect(workflowDisplayName('table.riff.pitches', 'both')).toBe('table.riff.pitches.both');
    expect(workflowDisplayName('canon.extraction', 'system')).toBe('canon.extraction.system');
    expect(workflowDisplayName('table.editor', 'editor')).toBe('table.editor');
    expect(workflowDisplayName('table.riff.writer', 'writer')).toBe('table.riff.writer');
    expect(workflowDisplayName('table.rewriter', 'writer')).toBe('table.rewriter.writer'); // NOT a substring match
    expect(workflowDisplayName('review.letter', null)).toBe('review.letter');
  });
});

// ---------------------------------------------------------------------------
// b — per-row ⓘ tooltip (keyboard-reachable, advisory only) + role suffix
// ---------------------------------------------------------------------------
describe('ModelsPanel — meta tooltip + role suffix (b/b2)', () => {
  it('each row renders a keyboard-reachable info control wired via aria-describedby', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(
      makeModels({
        routes: {
          'review.letter': {
            model: 'opus',
            effort: 'high',
            is_override: false,
            meta: {
              description: 'Writes the editorial letter — the reader-facing critique.',
              recommended_model: 'opus',
              recommended_effort: 'high',
              role: 'editor',
            },
          },
        },
        managed: [],
      }),
    );

    render(<ModelsPanel />);
    const info = await screen.findByTestId('bp-model-info-review.letter');
    const descId = info.getAttribute('aria-describedby')!;
    const tip = document.getElementById(descId)!;
    expect(tip.textContent).toContain('Writes the editorial letter');
    expect(tip.textContent).toContain('opus/high');
    info.focus();
    expect(info).toHaveFocus();

    // b2 — the displayed name carries the role suffix.
    const row = screen.getByTestId('bp-model-row-review.letter');
    expect(within(row).getByText('review.letter.editor')).toBeInTheDocument();
  });

  it('managed rows carry the tooltip + role suffix too', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(
      makeModels({
        routes: {},
        managed: [
          {
            workflow: 'canon.extraction',
            description: 'sonnet-high, managed by the extraction pipeline',
            meta: {
              description: 'Extracts canon facts from the manuscript.',
              recommended_model: 'sonnet',
              recommended_effort: 'high',
              role: 'system',
            },
          },
        ],
      }),
    );

    render(<ModelsPanel />);
    const managed = await screen.findByTestId('bp-managed-row-canon.extraction');
    // Role suffix on the step name.
    expect(within(managed).getByText('canon.extraction.system')).toBeInTheDocument();
    // Keyboard-reachable info control wired to a tooltip.
    const info = within(managed).getByTestId('bp-model-info-canon.extraction');
    const tip = document.getElementById(info.getAttribute('aria-describedby')!)!;
    expect(tip.textContent).toContain('Extracts canon facts');
    // F7 — a MANAGED row is not routable, so its tooltip must NOT recommend a
    // route the writer can't set: description only, no "Best fit" rec line.
    expect(tip.textContent).not.toContain('Best fit');
    expect(tip.textContent).not.toContain('sonnet/high');
  });

  it('a routable row still shows the "Best fit" recommendation line (F7)', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(
      makeModels({
        routes: {
          'review.letter': {
            model: 'opus',
            effort: 'high',
            is_override: false,
            meta: {
              description: 'Writes the editorial letter — the reader-facing critique.',
              recommended_model: 'opus',
              recommended_effort: 'high',
              role: 'editor',
            },
          },
        },
        managed: [],
      }),
    );

    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-review.letter');
    const info = within(row).getByTestId('bp-model-info-review.letter');
    const tip = document.getElementById(info.getAttribute('aria-describedby')!)!;
    expect(tip.textContent).toContain('Best fit');
    expect(tip.textContent).toContain('opus/high');
  });

  it('rows without meta render the bare workflow name and no info control (no dead ⓘ)', async () => {
    vi.mocked(api.getStudioModels).mockResolvedValue(
      makeModels({
        routes: {
          'review.letter': { model: 'opus', effort: 'high', is_override: false },
        },
        managed: [],
      }),
    );

    render(<ModelsPanel />);
    const row = await screen.findByTestId('bp-model-row-review.letter');
    // No ⓘ control when there's no meta — no dead control.
    expect(within(row).queryByTestId('bp-model-info-review.letter')).toBeNull();
    // Bare id, no role suffix.
    expect(within(row).getByText('review.letter')).toBeInTheDocument();
  });
});
