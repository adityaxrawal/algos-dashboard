import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";

/** ORD-02: full lifecycle of one order (state transitions, fills with costs + slippage) and ORD-03 cancel. */
export function OrderDrawer({ orderId, onClose }: { orderId: string; onClose: () => void }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "order", orderId], queryFn: () => v1.order(orderId) });
  const cancel = useMutation({
    mutationFn: () => v1.cancelOrder(orderId),
    onSuccess: () => { showToast("Order cancelled", "ok"); void qc.invalidateQueries({ queryKey: ["v1", "order", orderId] }); void qc.invalidateQueries({ queryKey: ["v1", "orders"] }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const o = q.data;
  return (
    <div className="panel" role="region" aria-label="Order detail">
      <div className="panel-head"><span>ORDER {orderId}</span><button className="btn btn-xs" onClick={onClose}>CLOSE</button></div>
      <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {q.isPending && <div className="mono muted">LOADING…</div>}
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {o && (
          <>
            <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>
              {o.mode?.toUpperCase()} · {o.strategy_id} · {o.symbol} {o.side} {o.filled_qty}/{o.qty} · {o.order_type} {o.product} · broker id {o.broker_order_id ?? "—"} · state <b>{o.state}</b>
              {o.reject_reason && <span className="neg"> — {o.reject_reason}</span>}
              {o.state === "submitted" && <> <button className="btn btn-xs" disabled={cancel.isPending} onClick={() => cancel.mutate()}>CANCEL ORDER</button></>}
            </div>
            <div className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>TIMELINE</div>
            {o.transitions.map((t, i) => (
              <div key={i} className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                <span className="muted">{t.ts_utc.slice(11, 23)}</span> {t.from_state ?? "∅"} → <b>{t.to_state}</b> {t.reason ?? ""}
              </div>
            ))}
            {o.fills.length > 0 && <div className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>FILLS</div>}
            {o.fills.map((f) => (
              <div key={f.fill_id} className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                {f.qty} @ {f.price}{f.slippage ? ` · slippage ${f.slippage} (${f.slippage_bps} bps vs ${f.ref_price})` : ""} ·{" "}
                {Object.entries(f.costs).filter(([, v]) => Number(v) !== 0).map(([k, v]) => `${k} ${v}`).join(" · ") || "no costs"}
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );
}
