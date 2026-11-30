import { useTerminalStore } from "../store/terminalStore";

/**
 * Backtest Lab workspace (F4).
 *
 * The previous implementation was wired to strategy-registry endpoints and
 * per-strategy run artifacts that were removed in the strategy strip
 * (see docs/_work/01-audit.md). The workspace is kept as an empty shell until
 * it is rebuilt against docs/DASHBOARD_SPEC.md ("Backtest lab") and
 * docs/API_SPEC.md (Phase 4 endpoints).
 */
export function BacktestLabView() {
  const apiError = useTerminalStore((s) => s.apiError);

  return (
    <div className="panel">
      <div className="panel-head">
        <span>BACKTEST LAB</span>
        <span className="muted">F4</span>
      </div>
      <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>
          NO BACKTESTS — 0 RUNS
        </div>
        <div className="muted mono" style={{ fontSize: "var(--fs-chrome)", lineHeight: 1.6 }}>
          The backtest workbench is being rebuilt as part of the platform reset:
          setup form, run queue, results and run history will return with the
          backtest milestone (see docs/ROADMAP.md). No strategies are registered yet.
        </div>
        {apiError && <div className="mono neg" style={{ fontSize: "var(--fs-chrome)" }}>{apiError}</div>}
      </div>
    </div>
  );
}
