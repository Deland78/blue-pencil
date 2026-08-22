import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { SearchBar, type SearchBarProps } from './SearchBar';

function setup(over: Partial<SearchBarProps> = {}) {
  const props: SearchBarProps = {
    query: '',
    onQueryChange: vi.fn(),
    caseSensitive: false,
    onToggleCase: vi.fn(),
    wholeWord: false,
    onToggleWholeWord: vi.fn(),
    count: null,
    onNext: vi.fn(),
    onPrev: vi.fn(),
    onClose: vi.fn(),
    ...over,
  };
  render(<SearchBar {...props} />);
  return props;
}

describe('SearchBar', () => {
  it('is a labelled search region', () => {
    setup({ scopeLabel: 'the Manuscript' });
    expect(screen.getByRole('search')).toBeInTheDocument();
    expect(screen.getByLabelText('Find in the Manuscript')).toBeInTheDocument();
  });

  it('renders the k-of-N tally', () => {
    setup({ query: 'cat', count: { current: 2, total: 5, capped: false } });
    expect(screen.getByTestId('bp-search-tally')).toHaveTextContent('2 of 5');
  });

  it('lays out the counter BETWEEN the prev/next arrows — ‹ N of M › (UAT 6)', () => {
    setup({ query: 'cat', count: { current: 3, total: 12, capped: false } });
    const nav = screen.getByTestId('bp-search-prev').parentElement!;
    const order = Array.from(nav.children).map((c) => (c as HTMLElement).dataset.testid);
    expect(order).toEqual(['bp-search-prev', 'bp-search-count', 'bp-search-next']);
  });

  it('shows the No matches empty state', () => {
    setup({ query: 'zzz', count: { current: 0, total: 0, capped: false } });
    expect(screen.getByTestId('bp-search-nomatch')).toBeInTheDocument();
  });

  it('shows the >cap notice honestly', () => {
    setup({ query: 'x', count: { current: 1, total: 342, capped: true } });
    expect(screen.getByTestId('bp-search-cap')).toHaveTextContent('first 300 of 342');
  });

  it('disables prev/next when there are no matches', () => {
    setup({ query: 'zzz', count: { current: 0, total: 0, capped: false } });
    expect(screen.getByTestId('bp-search-prev')).toBeDisabled();
    expect(screen.getByTestId('bp-search-next')).toBeDisabled();
  });

  it('next/prev fire the callbacks', () => {
    const p = setup({ query: 'cat', count: { current: 1, total: 3, capped: false } });
    fireEvent.click(screen.getByTestId('bp-search-next'));
    fireEvent.click(screen.getByTestId('bp-search-prev'));
    expect(p.onNext).toHaveBeenCalledOnce();
    expect(p.onPrev).toHaveBeenCalledOnce();
  });

  it('Enter steps next, Shift+Enter steps prev', () => {
    const p = setup({ query: 'cat', count: { current: 1, total: 3, capped: false } });
    const input = screen.getByTestId('bp-search-input');
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
    expect(p.onNext).toHaveBeenCalledOnce();
    expect(p.onPrev).toHaveBeenCalledOnce();
  });

  it('Esc closes', () => {
    const p = setup();
    fireEvent.keyDown(screen.getByRole('search'), { key: 'Escape' });
    expect(p.onClose).toHaveBeenCalledOnce();
  });

  it('case + whole-word toggles are aria-pressed and fire', () => {
    const p = setup({ caseSensitive: true });
    expect(screen.getByTestId('bp-search-case')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('bp-search-word')).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(screen.getByTestId('bp-search-word'));
    expect(p.onToggleWholeWord).toHaveBeenCalledOnce();
  });

  it('hides the replace row when not writable', () => {
    setup({ writable: false });
    expect(screen.queryByTestId('bp-search-replace-row')).not.toBeInTheDocument();
  });

  it('renders the replace row when writable and wires replace/replace-all', () => {
    const onReplaceCurrent = vi.fn();
    const onReplaceAll = vi.fn();
    setup({
      writable: true,
      query: 'cat',
      count: { current: 1, total: 2, capped: false },
      onReplaceCurrent,
      onReplaceAll,
    });
    const input = screen.getByTestId('bp-search-replace-input');
    fireEvent.change(input, { target: { value: 'dog' } });
    fireEvent.click(screen.getByTestId('bp-search-replace'));
    fireEvent.click(screen.getByTestId('bp-search-replace-all'));
    expect(onReplaceCurrent).toHaveBeenCalledWith('dog');
    expect(onReplaceAll).toHaveBeenCalledWith('dog');
  });

  it('disables replace buttons with no matches', () => {
    setup({ writable: true, query: 'zzz', count: { current: 0, total: 0, capped: false } });
    expect(screen.getByTestId('bp-search-replace')).toBeDisabled();
    expect(screen.getByTestId('bp-search-replace-all')).toBeDisabled();
  });

  it('shows a loading label', () => {
    setup({ loading: true, loadingLabel: 'Searching the whole conversation…' });
    expect(screen.getByTestId('bp-search-loading')).toHaveTextContent(
      'Searching the whole conversation…',
    );
  });

  it('shows a fetch error with retry', () => {
    const onRetry = vi.fn();
    setup({ error: 'Could not load the thread', onRetry });
    expect(screen.getByTestId('bp-search-error')).toHaveTextContent('Could not load the thread');
    fireEvent.click(screen.getByTestId('bp-search-retry'));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});
