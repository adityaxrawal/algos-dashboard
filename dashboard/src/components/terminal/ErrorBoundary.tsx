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
        <div className="panel" style={{ borderColor: "var(--neg)", margin: 12 }}>
          <div className="panel-head" style={{ color: "var(--neg)" }}>
            <span>UI RENDER ERROR {this.props.label ? `(${this.props.label})` : ""}</span>
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className="mono neg">{this.state.error.message || "Unexpected render failure"}</div>
            <div style={{ display: "flex", gap: 8 }}>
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
