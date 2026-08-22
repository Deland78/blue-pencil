/**
 * CanonBookDoc (GW3 Phase 1, Task 5) — approved canon, read like a book.
 * Real data (browseCanon) → entity headings + facts (id + text + meta), each a
 * stable data-pid. Plus empty/loading/error.
 *
 * GW 3.4 (Tasks 6–7): writer-held controls — per-row Edit · Retire and an
 * "Add a fact" form. NO Crosscheck here (that ships in PR 2).
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, within, fireEvent, waitFor } from '@testing-library/react';
import { CanonBookDoc } from './CanonBookDoc';
import { ManuscriptApiError, type CanonBrowse } from '../api';
import * as api from '../api';

vi.mock('../api', async (importActual) => {
  const actual = await importActual<typeof import('../api')>();
  return {
    ...actual,
    browseCanon: vi.fn(),
    createCanonFact: vi.fn(),
    updateCanonFact: vi.fn(),
    retireCanonFact: vi.fn(),
  };
});
const browseCanon = vi.mocked(api.browseCanon);
const createCanonFact = vi.mocked(api.createCanonFact);
const updateCanonFact = vi.mocked(api.updateCanonFact);
const retireCanonFact = vi.mocked(api.retireCanonFact);

const BROWSE: CanonBrowse = {
  approved_count: 2,
  groups: [
    {
      entity_slug: 'mina',
      entity_name: 'Mina',
      entity_type: 'character',
      facts: [
        { id: 'f5', text: 'Mina has a daughter in Vancouver she never names aloud.', importance: 'critical', effective_from: 1 },
      ],
    },
    {
      entity_slug: 'the-relay',
      entity_name: 'The Relay',
      entity_type: 'object',
      facts: [{ id: 'f3', text: 'The relay takes seventy-two hours to collapse.', importance: 'normal', effective_from: null }],
    },
  ],
};

/** The row element for a fact id (its stable data-pid host). */
function row(container: HTMLElement, factId: string): HTMLElement {
  const el = container.querySelector(`[data-pid="${factId}"]`);
  if (!el) throw new Error(`no row for ${factId}`);
  return el as HTMLElement;
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('CanonBookDoc', () => {
  it('groups approved facts by entity, each fact with its id + a data-pid', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');
    expect(screen.getByText('The Relay')).toBeInTheDocument();
    const f5 = container.querySelector('[data-pid="f5"]');
    expect(f5).toHaveTextContent(/daughter in Vancouver/i);
    expect(f5).toHaveTextContent('f5');
    expect(f5).toHaveTextContent(/critical/i);
    expect(f5).toHaveAttribute('data-doc', 'canon');
    expect(container.querySelector('[data-pid="f3"]')).toHaveTextContent(/seventy-two hours/i);
  });

  it('shows the empty state when no facts are approved', async () => {
    browseCanon.mockResolvedValue({ groups: [], approved_count: 0 });
    render(<CanonBookDoc projectId="p1" />);
    expect(await screen.findByTestId('bp-canon-empty')).toHaveTextContent(/canon book is empty/i);
  });

  it('shows a loading skeleton then an honest error', async () => {
    browseCanon.mockRejectedValue(new ManuscriptApiError(500, 'canon down'));
    render(<CanonBookDoc projectId="p1" />);
    expect(screen.getByTestId('bp-canon-loading')).toBeInTheDocument();
    expect(await screen.findByTestId('bp-canon-error')).toHaveTextContent(/canon down/i);
  });

  // --- GW 3.4 Task 6: per-row Edit · Retire -------------------------------

  it('renders Edit and Retire on every fact row, always visible and keyboard-reachable', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');
    for (const id of ['f5', 'f3']) {
      const r = row(container, id);
      const edit = within(r).getByRole('button', { name: /edit/i });
      const retire = within(r).getByRole('button', { name: /retire/i });
      // Real buttons (focusable / tab-reachable), rendered unconditionally —
      // not behind a hover gate (the 3.1 #1 lesson).
      expect(edit).toBeInstanceOf(HTMLButtonElement);
      expect(retire).toBeInstanceOf(HTMLButtonElement);
      // No Crosscheck here: this render omits `onCrosscheck`, so the (PR-2,
      // conditional) control doesn't render — no dead control.
      expect(within(r).queryByRole('button', { name: /crosscheck/i })).toBeNull();
    }
  });

  it('Edit opens the row inline pre-filled and PUTs on save, then refetches', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    updateCanonFact.mockResolvedValue({ id: 'f9', status: 'approved' });
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /edit/i }));
    const textarea = within(row(container, 'f5')).getByLabelText(/fact text/i) as HTMLTextAreaElement;
    expect(textarea.value).toMatch(/daughter in Vancouver/i); // pre-filled
    fireEvent.change(textarea, { target: { value: 'Mina has a son in Vancouver.' } });
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /^save/i }));

    await waitFor(() =>
      expect(updateCanonFact).toHaveBeenCalledWith('p1', 'f5', {
        text: 'Mina has a son in Vancouver.',
        entity_name: 'Mina',
        importance: 'critical',
        effective_from: 1,
      }),
    );
    // success → refetch (browseCanon called again beyond the initial load)
    await waitFor(() => expect(browseCanon).toHaveBeenCalledTimes(2));
  });

  it('Retire shows a confirm naming the fact; Keep makes no API call; Retire calls + refetches', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    retireCanonFact.mockResolvedValue({ id: 'f5', status: 'retired' });
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /retire/i }));
    // confirm names the fact + warns it leaves every future AI call
    const r = row(container, 'f5');
    expect(r).toHaveTextContent(/retire this fact\?/i);
    expect(r).toHaveTextContent(/every future AI call/i);

    // Keep → no call, confirm dismissed
    fireEvent.click(within(r).getByRole('button', { name: /keep/i }));
    expect(retireCanonFact).not.toHaveBeenCalled();

    // Retire for real → call + refetch
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /retire/i }));
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /^retire\b/i, hidden: false }));
    await waitFor(() => expect(retireCanonFact).toHaveBeenCalledWith('p1', 'f5'));
    await waitFor(() => expect(browseCanon).toHaveBeenCalledTimes(2));
  });

  it('a failed row mutation renders a sanitized inline error on that row', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    retireCanonFact.mockRejectedValue(new ManuscriptApiError(500, 'internal boom'));
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /retire/i }));
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /^retire\b/i }));

    const err = await within(row(container, 'f5')).findByRole('alert');
    expect(err).toHaveTextContent(/internal boom/i);
    expect(err).not.toHaveTextContent(/500/); // no raw status leak
  });

  it('a 409 edit refusal surfaces the queue pointer message', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    updateCanonFact.mockRejectedValue(
      new ManuscriptApiError(
        409,
        'A concurrent change beat this edit — your new text is waiting in the review queue.',
      ),
    );
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /edit/i }));
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /^save/i }));

    const err = await within(row(container, 'f5')).findByRole('alert');
    expect(err).toHaveTextContent(/waiting in the review queue/i);
  });

  it('locks EVERY row while one mutation is in flight (no cross-row double-submit)', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    let resolveRetire: (v: unknown) => void = () => {};
    retireCanonFact.mockReturnValue(
      new Promise((r) => {
        resolveRetire = r;
      }),
    );
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    // Start retiring f5 (its request never resolves until we say so).
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /retire/i }));
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /^retire\b/i }));

    // While f5's retire is in flight, the OTHER row (f3) is fully locked.
    await waitFor(() => {
      expect(within(row(container, 'f3')).getByRole('button', { name: /edit/i })).toBeDisabled();
      expect(within(row(container, 'f3')).getByRole('button', { name: /retire/i })).toBeDisabled();
    });

    resolveRetire({ id: 'f5', status: 'retired' });
    await waitFor(() =>
      expect(within(row(container, 'f3')).getByRole('button', { name: /edit/i })).toBeEnabled(),
    );
  });

  // --- GW 3.4 Task 7: Add-a-fact form + empty CTA + dedupe note ------------

  it('header "Add a fact" opens the inline form; Add disabled only while empty or busy', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    expect(screen.queryByLabelText(/new fact text/i)).toBeNull(); // closed by default
    fireEvent.click(screen.getByRole('button', { name: /add a fact/i }));

    const textarea = screen.getByLabelText(/new fact text/i);
    const add = screen.getByRole('button', { name: /^add fact/i });
    expect(add).toBeDisabled(); // empty
    fireEvent.change(textarea, { target: { value: 'The city runs on tidal power.' } });
    expect(add).toBeEnabled();
  });

  it('empty state offers the CTA with the D6 copy and can open the form', async () => {
    browseCanon.mockResolvedValue({ groups: [], approved_count: 0 });
    render(<CanonBookDoc projectId="p1" />);
    const empty = await screen.findByTestId('bp-canon-empty');
    expect(empty).toHaveTextContent(/add your first fact, or let the table propose them/i);

    fireEvent.click(screen.getByRole('button', { name: /add a fact/i }));
    expect(screen.getByLabelText(/new fact text/i)).toBeInTheDocument();
  });

  it('create posts the full body {text, entity_type, entity_name, importance, effective_from} and refetches', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    createCanonFact.mockResolvedValue({ id: 'f1' });
    render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    fireEvent.click(screen.getByRole('button', { name: /add a fact/i }));
    fireEvent.change(screen.getByLabelText(/new fact text/i), { target: { value: 'The city runs on tidal power.' } });
    fireEvent.change(screen.getByLabelText(/entity type/i), { target: { value: 'location' } });
    fireEvent.change(screen.getByLabelText(/^entity name$/i), { target: { value: 'The City' } });
    fireEvent.change(screen.getByLabelText(/^importance$/i), { target: { value: 'critical' } });
    fireEvent.change(screen.getByLabelText(/from scene/i), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: /^add fact/i }));

    await waitFor(() =>
      expect(createCanonFact).toHaveBeenCalledWith('p1', {
        text: 'The city runs on tidal power.',
        entity_type: 'location',
        entity_name: 'The City',
        importance: 'critical',
        effective_from: 3,
      }),
    );
    await waitFor(() => expect(browseCanon).toHaveBeenCalledTimes(2)); // refetch
  });

  it('a dedupe_hint_fact in the create response renders a non-blocking "Similar to" note', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    createCanonFact.mockResolvedValue({
      id: 'f1',
      dedupe_hint_fact: {
        fact_id: 'f5',
        entity_name: 'Mina',
        entity_type: 'character',
        text: 'Mina has a daughter in Vancouver she never names aloud.',
      },
    });
    render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    fireEvent.click(screen.getByRole('button', { name: /add a fact/i }));
    fireEvent.change(screen.getByLabelText(/new fact text/i), { target: { value: 'Mina has a kid in Vancouver.' } });
    fireEvent.click(screen.getByRole('button', { name: /^add fact/i }));

    const note = await screen.findByTestId('bp-canon-dupe');
    expect(note).toHaveTextContent(/similar to/i);
    expect(note).toHaveTextContent(/Mina/);
    // non-blocking: the create still landed (refetch fired)
    await waitFor(() => expect(browseCanon).toHaveBeenCalledTimes(2));
  });

  it('a create failure renders a sanitized inline error; the form stays populated', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    createCanonFact.mockRejectedValue(new ManuscriptApiError(422, 'Text looks like data, not a fact.'));
    render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');

    fireEvent.click(screen.getByRole('button', { name: /add a fact/i }));
    const textarea = screen.getByLabelText(/new fact text/i) as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: '{"k":"v"}' } });
    fireEvent.click(screen.getByRole('button', { name: /^add fact/i }));

    const err = await screen.findByRole('alert');
    expect(err).toHaveTextContent(/looks like data/i);
    expect(err).not.toHaveTextContent(/422/); // no raw status leak
    // form kept populated (not closed on failure)
    expect((screen.getByLabelText(/new fact text/i) as HTMLTextAreaElement).value).toBe('{"k":"v"}');
  });

  // --- GW 3.4 PR 2 Task 9: per-row Crosscheck action ----------------------

  it('renders a Crosscheck button on every row when onCrosscheck is wired; click fires it with the fact id', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    const onCrosscheck = vi.fn();
    const { container } = render(<CanonBookDoc projectId="p1" onCrosscheck={onCrosscheck} />);
    await screen.findByText('Mina');
    for (const id of ['f5', 'f3']) {
      const cc = within(row(container, id)).getByRole('button', { name: /crosscheck/i });
      // A real, keyboard-reachable button rendered unconditionally (no hover gate).
      expect(cc).toBeInstanceOf(HTMLButtonElement);
    }
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /crosscheck/i }));
    expect(onCrosscheck).toHaveBeenCalledWith('f5');
    // Edit/Retire untouched.
    expect(within(row(container, 'f5')).getByRole('button', { name: /edit/i })).toBeInTheDocument();
    expect(within(row(container, 'f5')).getByRole('button', { name: /retire/i })).toBeInTheDocument();
  });

  it('renders NO Crosscheck button when onCrosscheck is absent (no dead control)', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    const { container } = render(<CanonBookDoc projectId="p1" />);
    await screen.findByText('Mina');
    expect(within(row(container, 'f5')).queryByRole('button', { name: /crosscheck/i })).toBeNull();
  });

  it('the Crosscheck button holds a Crosschecking… busy state until the fire resolves', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    let resolveFire: () => void = () => {};
    const onCrosscheck = vi.fn().mockReturnValue(
      new Promise<void>((r) => {
        resolveFire = () => r();
      }),
    );
    const { container } = render(<CanonBookDoc projectId="p1" onCrosscheck={onCrosscheck} />);
    await screen.findByText('Mina');

    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /^crosscheck$/i }));
    // Busy label while the fire is in flight (per-row, not a global lock).
    await waitFor(() =>
      expect(within(row(container, 'f5')).getByRole('button', { name: /crosschecking/i })).toBeDisabled(),
    );
    // The OTHER row is NOT locked — a crosscheck is a fire-and-forget submit,
    // not a mutation that serializes the surface.
    expect(within(row(container, 'f3')).getByRole('button', { name: /^crosscheck$/i })).toBeEnabled();

    resolveFire();
    await waitFor(() =>
      expect(within(row(container, 'f5')).getByRole('button', { name: /^crosscheck$/i })).toBeEnabled(),
    );
  });

  it('Crosscheck is disabled while a mutation locks the surface', async () => {
    browseCanon.mockResolvedValue(BROWSE);
    let resolveRetire: (v: unknown) => void = () => {};
    retireCanonFact.mockReturnValue(
      new Promise((r) => {
        resolveRetire = r;
      }),
    );
    const { container } = render(<CanonBookDoc projectId="p1" onCrosscheck={vi.fn()} />);
    await screen.findByText('Mina');

    // Lock the surface with an in-flight retire on f5.
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /retire/i }));
    fireEvent.click(within(row(container, 'f5')).getByRole('button', { name: /^retire\b/i }));

    // f3's Crosscheck is disabled while any mutation is in flight.
    await waitFor(() =>
      expect(within(row(container, 'f3')).getByRole('button', { name: /crosscheck/i })).toBeDisabled(),
    );
    resolveRetire({ id: 'f5', status: 'retired' });
    await waitFor(() =>
      expect(within(row(container, 'f3')).getByRole('button', { name: /crosscheck/i })).toBeEnabled(),
    );
  });
});
