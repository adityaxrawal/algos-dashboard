import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { ContractNotePanel } from "./ContractNotePanel";

/** Audit log (kill switch, live confirmations, limit changes…) and contract-note cost reconciliation. */
export function AdvancedTab() {
  const q = useQuery({ queryKey: ["legacy", "audit"], queryFn: () => api.auditLog(100), refetchInterval: 30_000 });
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <ContractNotePanel />
      <div className="panel">
        <div className="panel-head"><span>AUDIT LOG ({q.data?.length ?? 0})</span></div>
        <div className="panel-body" style={{ overflow: "auto", maxHeight: 320 }}>
          {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
          {q.data?.length === 0 && <div className="mono muted">NO AUDIT ENTRIES.</div>}
          {q.data && q.data.length > 0 && (
            <table className="term-table">
              <thead><tr><th>UTC</th><th>ACTOR</th><th>ACTION</th><th>TARGET</th></tr></thead>
              <tbody>{q.data.map((r) => <tr key={r.id}><td className="muted">{r.ts_utc.slice(0, 19)}</td><td className="cyan">{r.actor}</td><td className="amber">{r.action}</td><td>{r.target}</td></tr>)}</tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
