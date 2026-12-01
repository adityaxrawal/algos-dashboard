import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";

/** Strategy library (F2) — STR-01. Empty by design until the strategy plugin milestone (M6). */
export function StrategyTerminalView() {
  const q = useQuery({ queryKey: ["v1", "strategies"], queryFn: v1.strategies });
  return (
    <div className="panel">
      <div className="panel-head"><span>STRATEGY LIBRARY</span><span className="muted">F2</span></div>
      <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {q.isPending && <div className="mono muted">LOADING…</div>}
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.isSuccess && q.data.items.length === 0 && (
          <div className="mono muted" style={{ fontSize: "var(--fs-chrome)", lineHeight: 1.6 }}>
            NO STRATEGIES REGISTERED — strategies are plugins (docs/STRATEGY_PLUGIN_CONTRACT.md) and arrive with M6.
          </div>
        )}
        {q.data?.items.length ? (
          <table className="term-table">
            <thead><tr><th>ID</th><th>NAME</th><th>VERSION</th><th>SUMMARY</th></tr></thead>
            <tbody>
              {q.data.items.map((s) => (
                <tr key={s.strategy_id}>
                  <td className="mono cyan">{s.strategy_id}</td><td className="mono">{s.name}</td>
                  <td className="mono">{s.version}</td><td className="mono muted">{s.summary}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </div>
    </div>
  );
}
