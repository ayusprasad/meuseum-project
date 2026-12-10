import React from 'react';

type State = { hasError: boolean; message: string };

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(error: unknown): State {
    const chunkFailure = error instanceof Error && /dynamically imported module|failed to fetch.*module/i.test(error.message);
    return {
      hasError: true,
      message: chunkFailure ? 'This page did not finish loading. Check the connection, then reload the latest version.' : error instanceof Error ? error.message : 'Something unexpected went wrong.',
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
      <section className="empty error-boundary" role="alert" aria-labelledby="error-boundary-title">
        <h2 id="error-boundary-title">This page could not open</h2>
        <p>{this.state.message}</p>
        <div className="error-actions">
          <button
            type="button"
            className="button dark"
            onClick={() => {
              if (this.state.message.includes('did not finish loading')) {
                const current = new URL(window.location.href);
                current.searchParams.set('_refresh', String(Date.now()));
                window.location.replace(current.toString());
              } else {
                this.setState({ hasError: false, message: '' });
              }
            }}
          >
            Try again
          </button>
          <a className="back" href="/">
            ← Scan another artifact
          </a>
        </div>
      </section>
    );
  }
}
