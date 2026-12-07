import React from "react";

interface Props {
  label?: string;
  children: React.ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    console.error(`[ErrorBoundary:${this.props.label ?? "root"}]`, error, info.componentStack);
  }

  render() {
    if (this.state.error) {
      return (
        <div className="panel u-bc-neg u-m-12px">
          <div className="panel-head u-c-neg">
            <span>UI RENDER ERROR {this.props.label ? `(${this.props.label})` : ""}</span>
          </div>
          <div className="panel-body u-d-flex u-fd-column u-gap-8px">
            <div className="mono neg">{this.state.error.message || "Unexpected render failure"}</div>
            <div className="u-d-flex u-gap-8px">
              <button className="btn btn-amber" onClick={() => this.setState({ error: null })}>
                RETRY VIEW
              </button>
              <button className="btn" onClick={() => window.location.reload()}>
                RELOAD TERMINAL
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
