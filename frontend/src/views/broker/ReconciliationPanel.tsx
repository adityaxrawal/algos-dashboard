import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { DataTable } from "../../components/ui/DataTable";
import { useTerminalStore } from "../../store/terminalStore";

type ReconState = Awaited<ReturnType<typeof v1.reconciliation>>;

function reconStatusClass(s: ReconState): string {
  if (s.status === "match") return "pos";
  return s.status === "pending" || s.stale ? "amber" : "neg";
}

function reconStaleSuffix(s: ReconState): string {
  return s.stale && s.status !== "pending" ? " (STALE > 5 min)" : "";
}

function reconStatusText(s: ReconState): string {
  const ackSuffix = s.acknowledged_by ? ` · acknowledged by ${s.acknowledged_by}` : "";
  const checked = s.checked_at ?? "never";
  return `${s.status.toUpperCase()}${reconStaleSuffix(s)} · last checked ${checked}${ackSuffix}`;
}

function ReconStatusLine({ s }: { s: ReconState }) {
  return (
    <div className={`mono ${reconStatusClass(s)}`} style={{ fontSize: "var(--fs-chrome)" }}>
      {reconStatusText(s)}
    </div>
  );
}

function ReconAckForm({
  actor,
  setActor,
  note,
  setNote,
  busy,
  onAck,
}: {
  actor: string;
  setActor: (v: string) => void;
  note: string;
  setNote: (v: string) => void;
  busy: boolean;
  onAck: () => void;
}) {
  const disabled = !actor.trim() || note.trim().length < 10 || busy;
  return (
    <div className="u-d-flex u-gap-6px u-fw-wrap">
      <label className="u-d-flex u-fd-column u-gap-3px u-w-140px"><span className="muted mono fs-micro">ACKNOWLEDGED BY</span>
        <input className="input" placeholder="your name" value={actor} onChange={(e) => setActor(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px u-flex-1 u-minw-220px"><span className="muted mono fs-micro">REASON</span>
        <input className="input" placeholder="why this difference is accepted (≥ 10 chars)" value={note} onChange={(e) => setNote(e.target.value)} /></label>
      <button className="btn btn-xs btn-neg" disabled={disabled} onClick={onAck}>ACKNOWLEDGE DIFFERENCE</button>
    </div>
  );
}

function useReconMutations(actor: string, note: string, setNote: (v: string) => void) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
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
  return { run, ack };
}

function UnknownBrokerOrders({ orders }: { orders: ReconState["unknown_open_orders"] }) {
  if (!orders?.length) return null;
  return (
    <div className="mono neg fs-chrome">
      Unknown working broker orders: {orders.map((o) => o.order_id).join(", ")} — cancel them at the broker (they cannot be acknowledged).
    </div>
  );
}

function ReconDiffsTable({ diffs }: { diffs: ReconState["diffs"] }) {
  return (
    <DataTable
      items={diffs.length ? diffs : undefined}
      headers={["SYMBOL", "SECURITY", "LOCAL", "BROKER", "Δ"]}
      renderRow={(d) => <tr key={d.security_id}><td className="mono">{d.symbol}</td><td className="mono muted">{d.security_id}</td><td className="mono r">{d.local_qty}</td><td className="mono r">{d.broker_qty}</td><td className="mono r neg">{d.delta}</td></tr>}
    />
  );
}

function canAckMismatch(s: ReconState): boolean {
  return s.status === "mismatch" && !(s.unknown_open_orders?.length);
}

function ReconBody({
  s,
  actor,
  setActor,
  note,
  setNote,
  ackPending,
  onAck,
}: {
  s: ReconState | undefined;
  actor: string;
  setActor: (v: string) => void;
  note: string;
  setNote: (v: string) => void;
  ackPending: boolean;
  onAck: () => void;
}) {
  if (!s) return null;
  return (
    <>
      <ReconStatusLine s={s} />
      <ReconDiffsTable diffs={s.diffs} />
      <UnknownBrokerOrders orders={s.unknown_open_orders} />
      {canAckMismatch(s) && <ReconAckForm actor={actor} setActor={setActor} note={note} setNote={setNote} busy={ackPending} onAck={onAck} />}
    </>
  );
}

/** Live reconciliation banner + diff view (DASHBOARD_SPEC §8): match / mismatch / acknowledged / pending. */
export function ReconciliationPanel() {
  const q = useQuery({ queryKey: ["v1", "reconciliation"], queryFn: v1.reconciliation, refetchInterval: 15_000 });
  const [actor, setActor] = useState("");
  const [note, setNote] = useState("");
  const { run, ack } = useReconMutations(actor, note, setNote);

  return (
    <div className="panel" aria-label="Live reconciliation">
      <div className="panel-head">
        <span>LIVE RECONCILIATION (BROKER vs LOCAL)</span>
        <button className="btn btn-xs btn-amber" disabled={run.isPending} onClick={() => run.mutate()}>RECONCILE NOW</button>
      </div>
      <div className="panel-body u-d-flex u-fd-column u-gap-6px">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        <ReconBody s={q.data} actor={actor} setActor={setActor} note={note} setNote={setNote} ackPending={ack.isPending} onAck={() => ack.mutate()} />
      </div>
    </div>
  );
}
