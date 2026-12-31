import { lazy } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { LazyScreen } from '../LazyScreen';

describe('LazyScreen', () => {
  it('shows a loading line, then the screen', async () => {
    const Screen = lazy(async () => ({ default: () => <p>the outline</p> }));
    render(<LazyScreen label="The outline"><Screen /></LazyScreen>);
    expect(screen.getByRole('status')).toHaveTextContent('Opening…');
    expect(await screen.findByText('the outline')).toBeInTheDocument();
  });

  it('explains a failed download and offers a reload', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const Screen = lazy(() => Promise.reject(new TypeError('Failed to fetch module')));
    render(<LazyScreen label="The outline"><Screen /></LazyScreen>);
    expect(await screen.findByRole('alert')).toHaveTextContent("The outline couldn't open");
    expect(screen.getByRole('button', { name: 'Reload the page' })).toBeInTheDocument();
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  });
});
