import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";

/** Live reconciliation banner + diff view (DASHBOARD_SPEC §8): match / mismatch / acknowledged / pending. */
export function ReconciliationPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "reconciliation"], queryFn: v1.reconciliation, refetchInterval: 15_000 });
  const [actor, setActor] = useState("");
  const [note, setNote] = useState("");
  const run = useMutation({
    mutationFn: v1.runReconciliation,
    onSuccess: (s) => { qc.setQueryData(["v1", "reconciliation"], s); showToast(`Reconciliation: ${s.status}`, s.status === "match" ? "ok" : "err"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const ack = useMutation({
    mutationFn: () => v1.acknowledgeReconciliation(actor.trim(), note.trim()),
    onSuccess: (s) => { qc.setQueryData(["v1", "reconciliation"], s); setNote(""); showToast("Mismatch acknowledged (audited)", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const s = q.data;
  const cls = !s ? "" : s.status === "match" ? "pos" : s.status === "pending" || s.stale ? "amber" : "neg";
  return (
    <div className="panel" aria-label="Live reconciliation">
      <div className="panel-head">
        <span>LIVE RECONCILIATION (BROKER vs LOCAL)</span>
        <button className="btn btn-xs btn-amber" disabled={run.isPending} onClick={() => run.mutate()}>RECONCILE NOW</button>
      </div>
      <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {s && (
          <div className={`mono ${cls}`} style={{ fontSize: "var(--fs-chrome)" }}>
            {s.status.toUpperCase()}{s.stale && s.status !== "pending" ? " (STALE > 5 min)" : ""} · last checked {s.checked_at ?? "never"}
            {s.acknowledged_by ? ` · acknowledged by ${s.acknowledged_by}` : ""}
          </div>
        )}
        {s && s.diffs.length > 0 && (
          <table className="term-table">
            <thead><tr><th>SYMBOL</th><th>SECURITY</th><th>LOCAL</th><th>BROKER</th><th>Δ</th></tr></thead>
            <tbody>{s.diffs.map((d) => <tr key={d.security_id}><td className="mono">{d.symbol}</td><td className="mono muted">{d.security_id}</td><td className="mono r">{d.local_qty}</td><td className="mono r">{d.broker_qty}</td><td className="mono r neg">{d.delta}</td></tr>)}</tbody>
          </table>
        )}
        {s?.unknown_open_orders && s.unknown_open_orders.length > 0 && (
          <div className="mono neg" style={{ fontSize: "var(--fs-chrome)" }}>Unknown working broker orders: {s.unknown_open_orders.map((o) => o.order_id).join(", ")} — cancel them at the broker (they cannot be acknowledged).</div>
        )}
        {s?.status === "mismatch" && !s.unknown_open_orders?.length && (
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <input className="input" placeholder="your name" value={actor} onChange={(e) => setActor(e.target.value)} style={{ width: 140 }} />
            <input className="input" placeholder="why this difference is accepted (≥ 10 chars)" value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: 1, minWidth: 220 }} />
            <button className="btn btn-xs btn-neg" disabled={!actor.trim() || note.trim().length < 10 || ack.isPending} onClick={() => ack.mutate()}>ACKNOWLEDGE DIFFERENCE</button>
          </div>
        )}
      </div>
    </div>
  );
}
