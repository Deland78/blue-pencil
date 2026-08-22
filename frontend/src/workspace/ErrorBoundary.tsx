/**
 * ErrorBoundary — a render crash in ONE region must not blank the whole app.
 *
 * React unmounts the entire tree when a component throws during render and no
 * boundary catches it. The workspace mounts many independent, data-driven rails;
 * without a boundary, a single rail choking on a malformed document takes the
 * manuscript and every other rail down with it (a blank screen, no recourse).
 *
 * This boundary isolates each wrapped region: the region shows a plain-words
 * fallback with the error text + a "Try again" (which re-mounts the children),
 * while its siblings keep working. It is a class component because that is the
 * only form React error boundaries take.
 */
import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props {
  children: ReactNode;
  /** Region name for the fallback copy + console tag, e.g. "The review rail". */
  label?: string;
  /** Custom fallback; defaults to the inline card below. */
  fallback?: (error: Error, reset: () => void) => ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Surface for diagnosis — the message is shown to the writer; the component
    // stack goes to the console so a developer can locate the throwing render.
    const tag = this.props.label ? `[ErrorBoundary ${this.props.label}]` : '[ErrorBoundary]';
     
    console.error(tag, error, info.componentStack);
  }

  reset = () => this.setState({ error: null });

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (this.props.fallback) return this.props.fallback(error, this.reset);
    return (
      <div className="bp-errbound" role="alert" data-testid="bp-errbound">
        <p className="bp-errbound-title">
          {this.props.label ? `${this.props.label} hit a problem` : 'Something went wrong here'}
        </p>
        <p className="bp-errbound-msg">{error.message || 'Unexpected error'}</p>
        <button type="button" className="bp-errbound-retry" onClick={this.reset}>
          Try again
        </button>
      </div>
    );
  }
}
