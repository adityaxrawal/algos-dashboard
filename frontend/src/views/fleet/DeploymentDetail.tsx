import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { useTerminalStore } from "../../store/terminalStore";
import { v1, type DeploymentV1, type PnlResp } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { depKeys } from "../../hooks/depKeys";
import { EquityChart } from "../backtest/EquityChart";
import { DriftTab } from "./DriftTab";
import { StructuresPanel } from "./StructuresPanel";
import { HCell, HGrid, Panel } from "../../components/ui";
import { DataTable } from "../../components/ui/DataTable";
import { Loading } from "../../components/ui/States";
import { OrderCoreCells } from "../shared/OrderCells";
import { decSign } from "../../utils/decimal";
import { fmtDec } from "../../utils/decimalFormat";
import { isStaleLtp } from "../../utils/timeFormat";

const pnlClass = (s: string | null | undefined) => (Number(s) > 0 ? "pos" : Number(s) < 0 ? "neg" : "");

/** Deployment detail as a hierarchical grid (was six tabs): P&L leads, overview beside it, then positions/orders and drift/logs. */
export function DeploymentDetail({ dep }: { dep: DeploymentV1 }) {
  const id = dep.deployment_id;
  const active = ["running", "pausing", "paused"].includes(dep.state);

  return (
    <div className="stack" data-testid="dep-detail">
      <div className="hg-title mono"><span className="amber">{dep.strategy_id.toUpperCase()}</span><span className="muted">{id}</span></div>
      <HGrid>
        <HCell span={8}><Panel title="P&L"><Pnl id={id} live={active} /></Panel></HCell>
        <HCell span={4}><Panel title="OVERVIEW"><div className="u-ov-auto u-maxh-320px"><Overview dep={dep} /></div></Panel></HCell>
        <HCell span={5}><Panel title="POSITIONS"><div className="u-ov-auto u-maxh-320px"><Positions id={id} flattenable={active} /></div></Panel></HCell>
        <HCell span={7}><Panel title="ORDERS"><div className="u-ov-auto u-maxh-320px"><Orders id={id} /></div></Panel></HCell>
        <HCell span={12}><Panel title="STRUCTURES"><StructuresPanel dep={dep} flattenable={active} /></Panel></HCell>
        <HCell span={6}><Panel title="DRIFT"><div className="u-ov-auto u-maxh-320px"><DriftTab dep={dep} /></div></Panel></HCell>
        <HCell span={6}><Panel title="LOGS"><div className="u-ov-auto u-maxh-320px"><Logs id={id} /></div></Panel></HCell>
      </HGrid>
    </div>
  );
}

function PreflightCheckRow({ c }: { c: { id: string; passed: boolean; blocking?: boolean; detail: string } }) {
  const status = c.passed ? { cls: "pos", label: "PASS" } : c.blocking ? { cls: "neg", label: "FAIL" } : { cls: "amber", label: "WARN" };
  return (
    <div className="mono fs-chrome">
      <span className={status.cls}>{status.label}</span> {c.id} — <span className="muted">{c.detail}</span>
    </div>
  );
}

function overviewMeta(dep: DeploymentV1) {
  return {
    riskStr: Object.keys(dep.risk).length ? JSON.stringify(dep.risk) : "defaults",
    started: dep.started_at ?? "—",
    stopped: dep.stopped_at ?? "—",
  };
}

function Overview({ dep }: { dep: DeploymentV1 }) {
  const pfQ = useQuery({
    queryKey: ["v1", "dep", dep.deployment_id, "preflight", dep.state],
    queryFn: () => v1.deploymentPreflight(dep.deployment_id),
  });
  const { riskStr, started, stopped } = overviewMeta(dep);
  return (
    <div className="u-d-flex u-fd-column u-gap-8px">
      <div className="mono u-fs-chrome u-lh-1-6">
        mode {dep.mode} · capital ₹{dep.capital} · instruments {dep.instrument_ids.length}<br />
        params {JSON.stringify(dep.params)}<br />
        risk {riskStr}<br />
        created {dep.created_at} · started {started} · stopped {stopped}
        {dep.error && <><br /><span className="neg">error: {dep.error}</span></>}
      </div>
      <div className="muted mono fs-micro">PRE-FLIGHT</div>
      {pfQ.isError && <ErrorCard err={pfQ.error} onRetry={() => void pfQ.refetch()} />}
      {pfQ.data?.checks.map((c) => <PreflightCheckRow key={c.id} c={c} />)}
    </div>
  );
}

type PositionItem = Awaited<ReturnType<typeof v1.deploymentPositions>>["items"][number];

const UNREALIZED_CLS: Record<number, string> = { 1: "pos", [-1]: "neg" };

function ltpTitleText(ltpTs: string | null | undefined, stale: boolean) {
  if (!ltpTs) return "no live quote";
  return stale ? `LTP @ ${ltpTs} (stale > 60s)` : `LTP @ ${ltpTs}`;
}

function positionLtpMeta(ltp: string | null | undefined, ltpTs: string | null | undefined) {
  const stale = isStaleLtp(ltpTs);
  return {
    ltpCls: stale ? "amber" : "",
    ltpTitle: ltpTitleText(ltpTs, stale),
    ltpText: ltp ?? "—",
  };
}

function positionDisplayMeta(p: PositionItem) {
  const unSign = decSign(p.unrealized) ?? 0;
  return {
    ...positionLtpMeta(p.ltp, p.ltp_ts),
    unCls: UNREALIZED_CLS[unSign] ?? "",
    exposure: fmtDec(p.notional ?? p.avg_price),
  };
}

function PositionRow({ p, flattenable, onFlatten }: { p: PositionItem; flattenable: boolean; onFlatten: () => void }) {
  const m = positionDisplayMeta(p);
  return (
    <tr>
      <td className="mono">{p.symbol}{p.leg_group_id && <span className="muted"> [{p.leg_group_id}]</span>}</td>
      <td className="mono">{p.product}</td>
      <td className="mono r">{p.qty}</td>
      <td className="mono r">{p.avg_price}</td>
      <td className={`mono r ${m.ltpCls}`} title={m.ltpTitle}>{m.ltpText}</td>
      <td className={`mono r ${m.unCls}`}>{fmtDec(p.unrealized, { sign: true })}</td>
      <td className="mono r">{m.exposure}</td>
      <td>{flattenable && <button className="btn btn-xs btn-neg" onClick={onFlatten}>FLATTEN</button>}</td>
    </tr>
  );
}

function Positions({ id, flattenable }: { id: string; flattenable: boolean }) {
  const showToast = useTerminalStore((st) => st.showToast);
  const qc = useQueryClient();
  const [target, setTarget] = useState<string | null>(null);
  const flat = useMutation({
    mutationFn: (symbol: string) => v1.flatten([`${id}:${symbol}`], symbol),
    onSuccess: () => { showToast("Flatten queued", "ok"); setTarget(null); void qc.invalidateQueries({ queryKey: depKeys.positions(id) }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const q = useQuery({ queryKey: depKeys.positions(id), queryFn: () => v1.deploymentPositions(id), refetchInterval: 15_000 });
  return (
    <>
      {target && (
        <TypedConfirm title={`FLATTEN ${target}`} phrase={target} actionLabel="FLATTEN AT MARKET" busy={flat.isPending}
          onConfirm={() => flat.mutate(target)} onCancel={() => setTarget(null)}>
          <div className="mono fs-chrome">A market order closes the whole position through the risk gate.</div>
        </TypedConfirm>
      )}
      <DataTable
        query={q}
        showLoading
        items={q.data?.items}
        emptyText="NO OPEN POSITIONS."
        headers={["SYMBOL", "PRODUCT", "QTY", "AVG", "LTP", "MTM", "EXPOSURE", ""]}
        renderRow={(p) => <PositionRow key={p.symbol} p={p} flattenable={flattenable} onFlatten={() => setTarget(p.symbol)} />}
      />
    </>
  );
}

type OrderItem = Awaited<ReturnType<typeof v1.deploymentOrders>>["items"][number];

type OrderFill = OrderItem["fills"][number];

function formatFillCosts(f: OrderFill) {
  const costs = Object.entries(f.costs).filter(([, v]) => Number(v) !== 0);
  return {
    costTitle: costs.map(([k, v]) => `${k}: ${v}`).join("\n"),
    costText: costs.length ? costs.map(([k, v]) => `${k} ${v}`).join(" · ") : "—",
  };
}

function formatFillMeta(f: OrderFill) {
  return {
    price: f.price,
    refTitle: f.ref_price ? `reference ${f.ref_price}` : "reference price not recorded",
    slippageText: f.slippage ? `${f.slippage} (${f.slippage_bps} bps)` : "—",
    ...formatFillCosts(f),
  };
}

function orderFillMeta(o: OrderItem) {
  const f = o.fills[0];
  const reason = o.reject_reason ?? "";
  if (!f) {
    return { price: "—", refTitle: "reference price not recorded", slippageText: "—", costTitle: "", costText: "—", reason };
  }
  return { ...formatFillMeta(f), reason };
}

function OrderRow({ o, cancelPending, onCancel }: { o: OrderItem; cancelPending: boolean; onCancel: () => void }) {
  const m = orderFillMeta(o);
  return (
    <tr>
      <td className="mono muted">{o.created_at.slice(11, 19)}</td>
      <OrderCoreCells symbol={o.symbol} side={o.side} filledQty={o.filled_qty} qty={o.qty} state={o.state} />
      <td className="mono r">{m.price}</td>
      <td className="mono r" title={m.refTitle}>{m.slippageText}</td>
      <td className="mono" title={m.costTitle}>{m.costText}</td>
      <td className="mono muted">{m.reason}</td>
      <td>{o.state === "submitted" && <button className="btn btn-xs" disabled={cancelPending} onClick={onCancel}>CANCEL</button>}</td>
    </tr>
  );
}

function Orders({ id }: { id: string }) {
  const showToast = useTerminalStore((st) => st.showToast);
  const qc = useQueryClient();
  const cancel = useMutation({
    mutationFn: (orderId: string) => v1.cancelOrder(orderId),
    onSuccess: () => { showToast("Order cancelled", "ok"); void qc.invalidateQueries({ queryKey: depKeys.orders(id) }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const q = useQuery({ queryKey: depKeys.orders(id), queryFn: () => v1.deploymentOrders(id, { limit: 100 }), refetchInterval: 15_000 });
  return (
    <DataTable
      query={q}
      showLoading
      items={q.data?.items}
      emptyText="NO ORDERS YET."
      headers={["TIME", "SYMBOL", "SIDE", "QTY", "STATE", "FILL PRICE", "SLIPPAGE", "COSTS", "REASON", ""]}
      renderRow={(o) => <OrderRow key={o.order_id} o={o} cancelPending={cancel.isPending} onCancel={() => cancel.mutate(o.order_id)} />}
    />
  );
}

function mergePnlSeries(prev: PnlResp | undefined, res: PnlResp, lastTs: string | undefined): PnlResp {
  if (!prev || !lastTs) return res;
  const series = res.series.length ? [...prev.series, ...res.series] : prev.series;
  return { ...res, series };
}

async function fetchPnlDelta(qc: ReturnType<typeof useQueryClient>, id: string): Promise<PnlResp> {
  const prev = qc.getQueryData<PnlResp>([...depKeys.pnl(id), "full"]);
  const lastTs = prev?.series[prev.series.length - 1]?.ts;
  const res = await v1.deploymentPnl(id, lastTs ? { since: lastTs } : {});
  return mergePnlSeries(prev, res, lastTs);
}

function PnlKpiStrip({ d }: { d: PnlResp }) {
  return (
    <div className="kpi-strip">
      <div className="kpi-box"><div className="kpi-label">REALIZED</div><div className={`kpi-val ${pnlClass(d.realized)}`}>{d.realized}</div></div>
      <div className="kpi-box"><div className="kpi-label">UNREALIZED</div><div className={`kpi-val ${pnlClass(d.unrealized)}`}>{d.unrealized}</div></div>
      <div className="kpi-box"><div className="kpi-label">EQUITY</div><div className="kpi-val">{d.equity ?? "—"}</div></div>
    </div>
  );
}

function Pnl({ id, live }: { id: string; live: boolean }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: [...depKeys.pnl(id), "full"],
    queryFn: () => fetchPnlDelta(qc, id),
    refetchInterval: live ? 20_000 : false,
  });
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const d = q.data;
  return (
    <div className="u-d-flex u-fd-column u-gap-8px">
      <PnlKpiStrip d={d} />
      <EquityChart points={d.series.map((p) => ({ ts: p.ts, equity: Number(p.equity) }))} />
    </div>
  );
}

function Logs({ id }: { id: string }) {
  const [level, setLevel] = useState("");
  const q = useQuery({
    queryKey: [...depKeys.logs(id), level],
    queryFn: () => v1.deploymentLogs(id, { level: level || undefined, limit: 200 }),
    refetchInterval: 5_000,
  });
  return (
    <div>
      <select className="select" value={level} onChange={(e) => setLevel(e.target.value)}>
        <option value="">ALL LEVELS</option><option value="INFO">INFO</option>
        <option value="WARNING">WARNING</option><option value="ERROR">ERROR</option>
      </select>
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {q.data?.items.length === 0 && <div className="mono muted">NO LOG LINES.</div>}
      {q.data?.items.map((l) => (
        <div key={l.id} className="mono fs-micro">
          <span className="muted">{l.ts.slice(11, 23)}</span>{" "}
          <span className={l.level === "ERROR" ? "neg" : l.level === "WARNING" ? "amber" : ""}>{l.level}</span> {l.message}
        </div>
      ))}
    </div>
  );
}
