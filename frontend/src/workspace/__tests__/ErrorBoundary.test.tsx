/**
 * ErrorBoundary — a child render crash must NOT propagate (which would blank the
 * whole app); it shows a fallback with the error message + a working "Try again".
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { ErrorBoundary } from '../ErrorBoundary';

function Boom({ shouldThrow }: { shouldThrow: boolean }): React.ReactElement {
  if (shouldThrow) throw new Error('kaboom in the rail');
  return <div>healthy child</div>;
}

describe('ErrorBoundary', () => {
  beforeEach(() => {
    // React logs the caught error to console.error; silence it for a clean run.
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders children when they do not throw', () => {
    render(
      <ErrorBoundary label="The review rail">
        <Boom shouldThrow={false} />
      </ErrorBoundary>,
    );
    expect(screen.getByText('healthy child')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-errbound')).toBeNull();
  });

  it('catches a child crash and shows a labelled fallback with the message', () => {
    render(
      <ErrorBoundary label="The review rail">
        <Boom shouldThrow />
      </ErrorBoundary>,
    );
    expect(screen.getByTestId('bp-errbound')).toBeInTheDocument();
    expect(screen.getByText(/The review rail hit a problem/)).toBeInTheDocument();
    expect(screen.getByText('kaboom in the rail')).toBeInTheDocument();
  });

  it('"Try again" re-mounts the children (recovers when the cause is gone)', () => {
    function Harness() {
      // Toggling the child's throw simulates the underlying data being fixed.
      return <Boom shouldThrow={false} />;
    }
    const { rerender } = render(
      <ErrorBoundary label="The review rail">
        <Boom shouldThrow />
      </ErrorBoundary>,
    );
    expect(screen.getByTestId('bp-errbound')).toBeInTheDocument();

    // The child no longer throws; clicking reset clears the boundary's error.
    rerender(
      <ErrorBoundary label="The review rail">
        <Harness />
      </ErrorBoundary>,
    );
    fireEvent.click(screen.getByText('Try again'));
    expect(screen.getByText('healthy child')).toBeInTheDocument();
    expect(screen.queryByTestId('bp-errbound')).toBeNull();
  });
});
