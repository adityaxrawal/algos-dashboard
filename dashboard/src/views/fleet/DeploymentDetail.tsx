import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { TypedConfirm } from "../../components/terminal/TypedConfirm";
import { useTerminalStore } from "../../store/terminalStore";
import { v1, type DeploymentV1, type PnlResp } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { depKeys } from "../../hooks/useDeploymentStream";
import { EquityChart } from "../backtest/EquityChart";
import { DriftTab } from "./DriftTab";
import { StructuresPanel } from "./StructuresPanel";
import { HCell, HGrid, Panel } from "../../components/ui";
import { Loading } from "../../components/ui/States";
import { decSign, fmtDec } from "../../utils/decimal";
import { isStaleLtp } from "../../utils/structures";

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

function Overview({ dep }: { dep: DeploymentV1 }) {
  const pfQ = useQuery({
    queryKey: ["v1", "dep", dep.deployment_id, "preflight", dep.state],
    queryFn: () => v1.deploymentPreflight(dep.deployment_id),
  });
  return (
    <div className="u-d-flex u-fd-column u-gap-8px">
      <div className="mono u-fs-chrome u-lh-1-6">
        mode {dep.mode} · capital ₹{dep.capital} · instruments {dep.instrument_ids.length}<br />
        params {JSON.stringify(dep.params)}<br />
        risk {Object.keys(dep.risk).length ? JSON.stringify(dep.risk) : "defaults"}<br />
        created {dep.created_at} · started {dep.started_at ?? "—"} · stopped {dep.stopped_at ?? "—"}
        {dep.error && <><br /><span className="neg">error: {dep.error}</span></>}
      </div>
      <div className="muted mono fs-micro">PRE-FLIGHT</div>
      {pfQ.isError && <ErrorCard err={pfQ.error} onRetry={() => void pfQ.refetch()} />}
      {pfQ.data?.checks.map((c) => (
        <div key={c.id} className="mono fs-chrome">
          <span className={c.passed ? "pos" : c.blocking ? "neg" : "amber"}>{c.passed ? "PASS" : c.blocking ? "FAIL" : "WARN"}</span>{" "}
          {c.id} — <span className="muted">{c.detail}</span>
        </div>
      ))}
    </div>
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
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (q.data.items.length === 0) return <div className="mono muted">NO OPEN POSITIONS.</div>;
  return (
    <>
      {target && (
        <TypedConfirm title={`FLATTEN ${target}`} phrase={target} actionLabel="FLATTEN AT MARKET" busy={flat.isPending}
          onConfirm={() => flat.mutate(target)} onCancel={() => setTarget(null)}>
          <div className="mono fs-chrome">A market order closes the whole position through the risk gate.</div>
        </TypedConfirm>
      )}
      <table className="term-table">
        <thead><tr><th>SYMBOL</th><th>PRODUCT</th><th>QTY</th><th>AVG</th><th>LTP</th><th>MTM</th><th>EXPOSURE</th><th /></tr></thead>
        <tbody>
          {q.data.items.map((p) => {
            const stale = isStaleLtp(p.ltp_ts);
            const unSign = decSign(p.unrealized) ?? 0;
            return (
              <tr key={p.symbol}>
                <td className="mono">{p.symbol}{p.leg_group_id && <span className="muted"> [{p.leg_group_id}]</span>}</td>
                <td className="mono">{p.product}</td>
                <td className="mono r">{p.qty}</td>
                <td className="mono r">{p.avg_price}</td>
                <td className={`mono r ${stale ? "amber" : ""}`} title={p.ltp_ts ? `LTP @ ${p.ltp_ts}${stale ? " (stale > 60s)" : ""}` : "no live quote"}>
                  {p.ltp ?? "—"}
                </td>
                <td className={`mono r ${unSign > 0 ? "pos" : unSign < 0 ? "neg" : ""}`}>{fmtDec(p.unrealized, { sign: true })}</td>
                <td className="mono r">{fmtDec(p.notional ?? p.avg_price)}</td>
                <td>{flattenable && <button className="btn btn-xs btn-neg" onClick={() => setTarget(p.symbol)}>FLATTEN</button>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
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
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (q.data.items.length === 0) return <div className="mono muted">NO ORDERS YET.</div>;
  return (
    <table className="term-table">
      <thead><tr><th>TIME</th><th>SYMBOL</th><th>SIDE</th><th>QTY</th><th>STATE</th><th>FILL PRICE</th><th>SLIPPAGE</th><th>COSTS</th><th>REASON</th><th /></tr></thead>
      <tbody>
        {q.data.items.map((o) => {
          const f = o.fills[0];
          const costs = f ? Object.entries(f.costs).filter(([, v]) => Number(v) !== 0) : [];
          return (
            <tr key={o.order_id}>
              <td className="mono muted">{o.created_at.slice(11, 19)}</td>
              <td className="mono">{o.symbol}</td>
              <td className={`mono ${o.side === "BUY" ? "pos" : "neg"}`}>{o.side}</td>
              <td className="mono r">{o.filled_qty}/{o.qty}</td>
              <td className="mono">{o.state}</td>
              <td className="mono r">{f?.price ?? "—"}</td>
              <td className="mono r" title={f?.ref_price ? `reference ${f.ref_price}` : "reference price not recorded"}>
                {f?.slippage ? `${f.slippage} (${f.slippage_bps} bps)` : "—"}
              </td>
              <td className="mono" title={costs.map(([k, v]) => `${k}: ${v}`).join("\n")}>
                {costs.length ? costs.map(([k, v]) => `${k} ${v}`).join(" · ") : "—"}
              </td>
              <td className="mono muted">{o.reject_reason ?? ""}</td>
              <td>{o.state === "submitted" && <button className="btn btn-xs" disabled={cancel.isPending} onClick={() => cancel.mutate(o.order_id)}>CANCEL</button>}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Pnl({ id, live }: { id: string; live: boolean }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: [...depKeys.pnl(id), "full"],
    queryFn: async () => {
      const prev = qc.getQueryData<PnlResp>([...depKeys.pnl(id), "full"]);
      const lastTs = prev?.series.length ? prev.series[prev.series.length - 1].ts : undefined;
      const res = await v1.deploymentPnl(id, lastTs ? { since: lastTs } : {});
      if (!prev || !lastTs) return res;
      return { ...res, series: res.series.length ? [...prev.series, ...res.series] : prev.series };
    },
    refetchInterval: live ? 20_000 : false,
  });
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const d = q.data;
  return (
    <div className="u-d-flex u-fd-column u-gap-8px">
      <div className="kpi-strip">
        <div className="kpi-box"><div className="kpi-label">REALIZED</div><div className={`kpi-val ${pnlClass(d.realized)}`}>{d.realized}</div></div>
        <div className="kpi-box"><div className="kpi-label">UNREALIZED</div><div className={`kpi-val ${pnlClass(d.unrealized)}`}>{d.unrealized}</div></div>
        <div className="kpi-box"><div className="kpi-label">EQUITY</div><div className="kpi-val">{d.equity ?? "—"}</div></div>
      </div>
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
