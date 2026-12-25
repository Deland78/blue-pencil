/**
 * LazyScreen — wraps code that downloads on first use (`React.lazy`).
 *
 * Shows a quiet loading line, and an error with a page reload if the download
 * fails. It must be a reload: React remembers a failed `lazy` import, so
 * re-rendering would only fail again. `fullPage` is for whole routes, which have no
 * themed page around them until they load.
 */
import { Suspense, type ReactNode } from 'react';
import { ErrorBoundary } from './ErrorBoundary';

export function LazyScreen({ label, fullPage = false, children }: {
  label: string;
  fullPage?: boolean;
  children: ReactNode;
}) {
  const themed = (node: ReactNode) => (fullPage ? <div className="bp-root">{node}</div> : node);
  return (
    <ErrorBoundary
      label={label}
      fallback={() => themed(
        <div className="bp-errbound" role="alert" data-testid="bp-lazy-error">
          <p className="bp-errbound-title">{label} couldn't open</p>
          <p className="bp-errbound-msg">Check that Blue Pencil is still running, then reload.</p>
          <button
            type="button"
            className="bp-errbound-retry"
            onClick={() => window.location.reload()}
          >
            Reload the page
          </button>
        </div>,
      )}
    >
      <Suspense
        fallback={themed(
          <p className="bp-lazy-loading" role="status" data-testid="bp-lazy-loading">
            Opening…
          </p>,
        )}
      >
        {children}
      </Suspense>
    </ErrorBoundary>
  );
}
