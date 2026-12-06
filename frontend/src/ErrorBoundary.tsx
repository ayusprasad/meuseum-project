import React from 'react';

type State = { hasError: boolean; message: string };

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(error: unknown): State {
    return {
      hasError: true,
      message: error instanceof Error ? error.message : 'Something unexpected went wrong.',
    };
  }

  componentDidCatch(error: unknown) {
    // Keep error logging concise without exposing sensitive state.
    if (typeof console !== 'undefined' && console.error) {
      console.error('UI boundary caught error:', error instanceof Error ? error.message : 'unknown');
    }
  }

  render() {
    if (!this.state.hasError) return this.props.children;
    return (
      <div className="empty error-boundary" role="alert">
        <h1>Something went wrong</h1>
        <p>{this.state.message}</p>
        <div className="boundary-actions">
          <button
            type="button"
            className="button dark"
            onClick={() => this.setState({ hasError: false, message: '' })}
          >
            Try again
          </button>
          <a className="back" href="/">
            ← Scan another artifact
          </a>
        </div>
      </div>
    );
  }
}
