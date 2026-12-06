import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";
import { Loading } from "../../components/ui/States";

type OrderDetail = Awaited<ReturnType<typeof v1.order>>;

function OrderFillLine({ f }: { f: OrderDetail["fills"][number] }) {
  const slip = f.slippage ? ` · slippage ${f.slippage} (${f.slippage_bps} bps vs ${f.ref_price})` : "";
  const costs = Object.entries(f.costs).filter(([, v]) => Number(v) !== 0).map(([k, v]) => `${k} ${v}`).join(" · ") || "no costs";
  return <div className="mono fs-micro">{f.qty} @ {f.price}{slip} · {costs}</div>;
}

function OrderTimeline({ transitions }: { transitions: OrderDetail["transitions"] }) {
  return (
    <>
      <div className="muted mono fs-micro">TIMELINE</div>
      {transitions.map((t, i) => (
        <div key={i} className="mono fs-micro">
          <span className="muted">{t.ts_utc.slice(11, 23)}</span> {t.from_state ?? "∅"} → <b>{t.to_state}</b> {t.reason ?? ""}
        </div>
      ))}
    </>
  );
}

function OrderFills({ fills }: { fills: OrderDetail["fills"] }) {
  if (fills.length === 0) return null;
  return (
    <>
      <div className="muted mono fs-micro">FILLS</div>
      {fills.map((f) => <OrderFillLine key={f.fill_id} f={f} />)}
    </>
  );
}

function OrderBody({ o, cancelPending, onCancel }: { o: OrderDetail; cancelPending: boolean; onCancel: () => void }) {
  return (
    <>
      <div className="mono fs-chrome">
        {o.mode?.toUpperCase()} · {o.strategy_id} · {o.symbol} {o.side} {o.filled_qty}/{o.qty} · {o.order_type} {o.product} · broker id {o.broker_order_id ?? "—"} · state <b>{o.state}</b>
        {o.reject_reason && <span className="neg"> — {o.reject_reason}</span>}
        {o.state === "submitted" && <> <button className="btn btn-xs" disabled={cancelPending} onClick={onCancel}>CANCEL ORDER</button></>}
      </div>
      <OrderTimeline transitions={o.transitions} />
      <OrderFills fills={o.fills} />
    </>
  );
}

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
  return (
    <div className="panel" role="region" aria-label="Order detail">
      <div className="panel-head"><span>ORDER {orderId}</span><button className="btn btn-xs" onClick={onClose}>CLOSE</button></div>
      <div className="panel-body u-d-flex u-fd-column u-gap-8px">
        {q.isPending && <Loading />}
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.data && <OrderBody o={q.data} cancelPending={cancel.isPending} onCancel={() => cancel.mutate()} />}
      </div>
    </div>
  );
}
