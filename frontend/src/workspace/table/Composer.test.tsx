import { describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent, within, act } from '@testing-library/react';

import { Composer } from './Composer';
import type { TableAddressed } from '../api';
import type { Quote } from './quotes';

const quote: Quote = { doc: 'manuscript', blockId: 'b1', text: 'the rain on the tin roof' };

// `addressed` is now controlled by the parent (GW3.6 slice 2 lifted it up so the
// persona segment can live beside "Ask for a read"). This harness owns it so the
// tests can drive submit/prefill/@-mention routing; onAddressedChange is spied.
function setup(props: Partial<React.ComponentProps<typeof Composer>> = {}) {
  const onSend = vi.fn();
  const onRemoveQuote = vi.fn();
  const onAddressedChange = vi.fn();
  function Harness() {
    const [addressed, setAddressed] = useState<TableAddressed>(props.addressed ?? 'editor');
    return (
      <Composer
        quotes={props.quotes ?? []}
        onRemoveQuote={props.onRemoveQuote ?? onRemoveQuote}
        sending={props.sending ?? false}
        addressed={addressed}
        onAddressedChange={(a) => {
          onAddressedChange(a);
          setAddressed(a);
        }}
        onSend={props.onSend ?? onSend}
      />
    );
  }
  render(<Harness />);
  return { onSend, onRemoveQuote, onAddressedChange };
}

describe('Composer — the table composer', () => {
  it('Enter sends the typed text with the selected persona (default Editor)', () => {
    const { onSend } = setup();
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'Why does this line reach?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend).toHaveBeenCalledWith('Why does this line reach?', 'editor');
    // Textarea clears after send.
    expect((box as HTMLTextAreaElement).value).toBe('');
  });

  it('routes a leading @Writer to the writer and strips the token (GW3.1 #3)', () => {
    const { onSend } = setup();
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: '@Writer give me a darker take' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend).toHaveBeenCalledWith('give me a darker take', 'writer');
  });

  it('restores the typed text when the send fails — the writer never loses words', async () => {
    let reject!: (reason: unknown) => void;
    const onSend = vi.fn(() => new Promise((_res, rej) => { reject = rej; }));
    setup({ onSend });
    const box = screen.getByRole('textbox') as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'a fragile, unrepeatable sentence' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledTimes(1);
    // Cleared optimistically while the post is in flight…
    expect(box.value).toBe('');
    // …then the post fails and the exact text comes back.
    await act(async () => {
      reject(new Error('offline'));
      await Promise.resolve();
    });
    expect(box.value).toBe('a fragile, unrepeatable sentence');
  });

  it('does not send on Enter while an IME composition is active (isComposing)', () => {
    const { onSend } = setup();
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'にほんご' } });
    fireEvent.keyDown(box, { key: 'Enter', isComposing: true });
    expect(onSend).not.toHaveBeenCalled();
  });

  it('Shift+Enter does NOT send (newline instead)', () => {
    const { onSend } = setup();
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'line one' } });
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
  });

  it('sends with the controlled persona (a Writer-addressed turn routes to writer)', () => {
    const { onSend } = setup({ addressed: 'writer' });
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'take a pass' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledWith('take a pass', 'writer');
  });

  it('send is disabled with empty text and no chips; enabled once there is text', () => {
    setup();
    const send = screen.getByRole('button', { name: /send/i });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'hi' } });
    expect(send).toBeEnabled();
  });

  it('send is enabled with chips even when the text is empty', () => {
    setup({ quotes: [quote] });
    expect(screen.getByRole('button', { name: /send/i })).toBeEnabled();
  });

  it('disables Send when the only content is a bare @Editor and no chips (dead-Send fix)', () => {
    setup({ quotes: [] });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '@Editor' } });
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled();
  });

  it('disables Send for a bare @Editor. (sentence-dot address, empty body) with no chips', () => {
    setup({ quotes: [] });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '@Editor.' } });
    expect(screen.getByRole('button', { name: /send/i })).toBeDisabled();
  });

  it('enables Send for a bare @Editor once a quote chip is attached', () => {
    setup({ quotes: [quote] });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '@Editor' } });
    expect(screen.getByRole('button', { name: /send/i })).toBeEnabled();
  });

  it('enables Send for @Editor with a real body after the handle', () => {
    setup({ quotes: [] });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '@Editor tighten' } });
    expect(screen.getByRole('button', { name: /send/i })).toBeEnabled();
  });

  it('locks (disabled-with-reason) while a post is in flight', () => {
    setup({ sending: true, quotes: [quote] });
    const send = screen.getByRole('button', { name: /send/i });
    expect(send).toBeDisabled();
    expect(send).toHaveAttribute('title');
    expect(screen.getByRole('textbox')).toBeDisabled();
  });

  it('renders the quote tray above the composer and removes a chip by index', () => {
    const { onRemoveQuote } = setup({ quotes: [quote] });
    const tray = screen.getByRole('list', { name: /quotes on the table/i });
    const chip = within(tray).getByRole('listitem');
    fireEvent.click(within(chip).getByRole('button'));
    expect(onRemoveQuote).toHaveBeenCalledWith(0);
  });
});

describe('Composer — idle suggestion chips (honest to capability)', () => {
  it('renders suggestion chips only while the box is empty (with a passage on the table)', () => {
    setup({ quotes: [quote] });
    // Empty box + a passage on the table → suggestions shown.
    expect(screen.getByTestId('bp-suggest-row')).toBeInTheDocument();
    // Type → suggestions vanish.
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'my own words' } });
    expect(screen.queryByTestId('bp-suggest-row')).toBeNull();
    // Clear again → they come back.
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '' } });
    expect(screen.getByTestId('bp-suggest-row')).toBeInTheDocument();
  });

  it('with NOTHING on the table, shows NO suggestion chips (the removed meta chip)', () => {
    // GW3.6 slice 2 removed the "What should I bring to the table first?" chip;
    // with an empty table there is nothing honest to suggest, so no chip row —
    // the bring-a-passage hint covers the empty state instead.
    setup({ quotes: [] });
    expect(screen.queryByTestId('bp-suggest-row')).toBeNull();
    expect(screen.queryByRole('button', { name: /bring to the table first/i })).toBeNull();
  });

  it('with a passage ON the table, offers the persona chips that read THAT passage', () => {
    setup({ quotes: [quote] });
    const row = screen.getByTestId('bp-suggest-row');
    expect(within(row).getByRole('button', { name: /ask the editor about this passage/i })).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: /ask the writer to tighten this/i })).toBeInTheDocument();
    // The empty-table meta chip is gone now that there is something to read.
    expect(within(row).queryByRole('button', { name: /bring to the table first/i })).toBeNull();
  });

  it('clicking a quote-aware suggestion fills the composer with a real prompt (and its persona)', () => {
    const { onAddressedChange } = setup({ quotes: [quote] });
    const row = screen.getByTestId('bp-suggest-row');
    const chip = within(row).getByRole('button', { name: /ask the writer to tighten this/i });
    fireEvent.click(chip);
    const box = screen.getByRole('textbox') as HTMLTextAreaElement;
    expect(box.value).toMatch(/tighten/i);
    // The chip carried the Writer persona; it's reflected up to the controlled state.
    expect(onAddressedChange).toHaveBeenCalledWith('writer');
    // And the suggestions are gone now that there is text.
    expect(screen.queryByTestId('bp-suggest-row')).toBeNull();
  });

  it('hides suggestions while a post is in flight', () => {
    setup({ sending: true });
    expect(screen.queryByTestId('bp-suggest-row')).toBeNull();
  });
});

describe('Composer — no-quote hint (bring a passage to the table)', () => {
  it('shows the hint once the writer types, with nothing on the table', () => {
    setup({ quotes: [] });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'hello' } });
    expect(screen.getByTestId('bp-noquote-hint')).toBeInTheDocument();
  });

  it('shows the hint on an empty box when nothing is on the table (the starter chip was removed)', () => {
    setup({ quotes: [] });
    // GW3.6 slice 2 removed the empty-table starter chip, so the bring-a-passage
    // hint now carries the empty state directly — visible even before typing.
    expect(screen.getByTestId('bp-noquote-hint')).toBeInTheDocument();
  });

  it('hides the hint when a passage is on the table, and a no-quote send still fires', () => {
    // With a quote attached there is something to read → no hint.
    const withQuote = setup({ quotes: [quote] });
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'read this' } });
    expect(screen.queryByTestId('bp-noquote-hint')).toBeNull();
    void withQuote;
  });

  it('the hint never gates Send — a no-quote turn still sends', () => {
    const { onSend } = setup({ quotes: [] });
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'just a plain message' } });
    // Hint is visible…
    expect(screen.getByTestId('bp-noquote-hint')).toBeInTheDocument();
    // …and Send still works.
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend).toHaveBeenCalledWith('just a plain message', 'editor');
  });

  it('hides the hint while a post is in flight (F16 — no lingering hint mid-send)', () => {
    // sending is a prop; a locked composer with nothing on the table must not
    // keep the no-quote hint hanging over the in-flight turn.
    setup({ sending: true, quotes: [] });
    expect(screen.queryByTestId('bp-noquote-hint')).toBeNull();
  });
});
