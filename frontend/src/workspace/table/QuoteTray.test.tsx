import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';

import { QuoteTray } from './QuoteTray';
import type { Quote } from './quotes';

const manuscriptQuote: Quote = { doc: 'manuscript', blockId: 'ab12cd', text: 'the rain fell hard on the tin roof' };
const letterQuote: Quote = { doc: 'letter', blockId: null, pid: 'p3', text: 'this scene drags a little in the middle' };

describe('QuoteTray', () => {
  it('renders nothing when there are no quotes', () => {
    const { container } = render(<QuoteTray quotes={[]} onRemove={vi.fn()} />);
    expect(container.firstChild).toBeNull();
  });

  it('stacks chips from different sources (a manuscript chip and a letter chip coexist)', () => {
    render(<QuoteTray quotes={[manuscriptQuote, letterQuote]} onRemove={vi.fn()} />);
    const chips = screen.getAllByRole('listitem');
    expect(chips).toHaveLength(2);
    expect(screen.getByText('Manuscript')).toBeInTheDocument();
    expect(screen.getByText("Editor's Letter")).toBeInTheDocument();
  });

  it('shows the source doc label and a truncated snippet', () => {
    const long = 'x'.repeat(200);
    render(<QuoteTray quotes={[{ doc: 'manuscript', blockId: 'z', text: long }]} onRemove={vi.fn()} />);
    const chip = screen.getByRole('listitem');
    const snippetEl = within(chip).getByText(/…/);
    // snippet trimmed to ~90 chars plus the framing quotes and ellipsis
    expect(snippetEl.textContent!.length).toBeLessThanOrEqual(94);
    // full text preserved for hover/title
    expect(snippetEl).toHaveAttribute('title', long);
  });

  it('removes a chip by index when its × button is clicked', () => {
    const onRemove = vi.fn();
    render(<QuoteTray quotes={[manuscriptQuote, letterQuote]} onRemove={onRemove} />);
    const chips = screen.getAllByRole('listitem');
    fireEvent.click(within(chips[1]).getByRole('button'));
    expect(onRemove).toHaveBeenCalledWith(1);
  });

  it('flashes only the chip at flashIndex (the "already on the table" pulse)', () => {
    const quotes = [manuscriptQuote, letterQuote];
    render(
      <QuoteTray quotes={quotes} onRemove={vi.fn()} flashIndex={1} flashSignal={1} />,
    );
    const chips = screen.getAllByRole('listitem');
    expect(chips[1]).toHaveClass('bp-qchip-flash');
    expect(chips[0]).not.toHaveClass('bp-qchip-flash');
  });

  it('re-fires the flash by remounting the chip on a new signal (CSS pulse replays)', () => {
    const quotes = [manuscriptQuote, letterQuote];
    const { rerender } = render(
      <QuoteTray quotes={quotes} onRemove={vi.fn()} flashIndex={0} flashSignal={1} />,
    );
    const before = screen.getAllByRole('listitem')[0];
    expect(before).toHaveClass('bp-qchip-flash');

    // A fresh signal on the SAME index remounts that chip so the pulse replays.
    rerender(
      <QuoteTray quotes={quotes} onRemove={vi.fn()} flashIndex={0} flashSignal={2} />,
    );
    const after = screen.getAllByRole('listitem')[0];
    expect(after).toHaveClass('bp-qchip-flash');
    expect(after).not.toBe(before); // a new DOM node — the animation restarts
  });
});
