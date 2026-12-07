import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { ContractNotePanel } from "./ContractNotePanel";

function AuditLogTable({ items }: { items: { id: number | string; ts_utc: string; actor: string; action: string; target: string }[] }) {
  if (items.length === 0) return <div className="mono muted">NO AUDIT ENTRIES.</div>;
  return (
    <table className="term-table">
      <thead><tr><th>UTC</th><th>ACTOR</th><th>ACTION</th><th>TARGET</th></tr></thead>
      <tbody>{items.map((r) => <tr key={r.id}><td className="muted">{r.ts_utc.slice(0, 19)}</td><td className="cyan">{r.actor}</td><td className="amber">{r.action}</td><td>{r.target}</td></tr>)}</tbody>
    </table>
  );
}

function AuditLogBody({
  isError,
  error,
  items,
  onRetry,
}: {
  isError: boolean;
  error: unknown;
  items: { id: number | string; ts_utc: string; actor: string; action: string; target: string }[] | undefined;
  onRetry: () => void;
}) {
  if (isError) return <ErrorCard err={error} onRetry={onRetry} />;
  if (!items) return null;
  return <AuditLogTable items={items} />;
}

/** Audit log (kill switch, live confirmations, limit changes…) and contract-note cost reconciliation. */
export function AdvancedTab() {
  const q = useQuery({ queryKey: ["legacy", "audit"], queryFn: () => api.auditLog(100), refetchInterval: 30_000 });
  const count = q.data ? q.data.length : 0;
  return (
    <div className="stack">
      <ContractNotePanel />
      <div className="panel">
        <div className="panel-head"><span>AUDIT LOG ({count})</span></div>
        <div className="panel-body u-ov-auto u-maxh-320px">
          <AuditLogBody isError={q.isError} error={q.error} items={q.data} onRetry={() => void q.refetch()} />
        </div>
      </div>
    </div>
  );
}
