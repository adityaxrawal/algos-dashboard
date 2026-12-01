import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/client";
import { v1, type OrderRow, type RiskEvent } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { TypedConfirm } from "../components/terminal/TypedConfirm";
import { depKeys } from "../hooks/useDeploymentStream";
import { useUrlState } from "../hooks/useUrlState";
import { useTerminalStore } from "../store/terminalStore";
import { Headroom } from "./blotter/Headroom";
import { OrderDrawer } from "./blotter/OrderDrawer";

/**
 * Blotter & Risk (F5) — DASHBOARD_SPEC §9/§10 on ORD-01..03, RSK-01..05.
 * Filters live in the URL (shareable); engage/release are typed-confirmation flows.
 */

type LimitKey = "max_daily_loss" | "max_open_positions" | "max_orders_per_day" | "max_position_value" | "max_total_capital" | "max_symbol_concentration_pct";
const LIMIT_FIELDS: { key: LimitKey; label: string }[] = [
  { key: "max_daily_loss", label: "MAX DAILY LOSS ₹" },
  { key: "max_open_positions", label: "MAX OPEN POSITIONS" },
  { key: "max_orders_per_day", label: "MAX ORDERS / DAY" },
  { key: "max_position_value", label: "MAX POSITION VALUE ₹ (raises the live ₹50,000 cap)" },
  { key: "max_total_capital", label: "MAX TOTAL CAPITAL ₹ ACROSS ACTIVE DEPLOYMENTS (checked at start)" },
  { key: "max_symbol_concentration_pct", label: "MAX % OF CAPITAL IN ONE SYMBOL, ALL DEPLOYMENTS COMBINED" },
];

function csv(rows: Record<string, unknown>[]): string {
  if (rows.length === 0) return "";
  const cols = Object.keys(rows[0]);
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  return [cols.join(","), ...rows.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n");
}
function download(name: string, text: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

function Blotter() {
  const [mode, setMode] = useUrlState("mode");
  const [status, setStatus] = useUrlState("status");
  const [symbol, setSymbol] = useUrlState("symbol");
  const [from, setFrom] = useUrlState("from");
  const [to, setTo] = useUrlState("to");
  const [selected, setSelected] = useUrlState("order");
  const q = useQuery({
    queryKey: ["v1", "orders", mode, status, symbol, from, to],
    queryFn: () => v1.orders({ mode, status, symbol: symbol.toUpperCase() || undefined, from, to, limit: 100 }),
    refetchInterval: 15_000,
  });
  const rows: OrderRow[] = q.data?.items ?? [];
  const rangeBad = from && to && (new Date(to).getTime() - new Date(from).getTime()) / 86_400_000 > 366;
  return (
    <>
      <div className="panel">
        <div className="panel-head">
          <span>BLOTTER</span>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <select className="select" aria-label="mode" value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="">ALL MODES</option><option value="paper">PAPER</option><option value="live">LIVE</option>
            </select>
            <select className="select" aria-label="status" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">ANY STATE</option>
              {["submitted", "filled", "rejected", "cancelled"].map((s) => <option key={s} value={s}>{s.toUpperCase()}</option>)}
            </select>
            <input className="input" aria-label="symbol" placeholder="SYMBOL" style={{ width: 90 }} value={symbol} onChange={(e) => setSymbol(e.target.value)} />
            <input className="input" aria-label="from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
            <input className="input" aria-label="to" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
            <button className="btn btn-xs" disabled={rows.length === 0} onClick={() => download("orders.csv", csv(rows as unknown as Record<string, unknown>[]))}>EXPORT CSV</button>
          </div>
        </div>
        <div className="panel-body" style={{ overflow: "auto", maxHeight: 340 }}>
          {rangeBad && <div className="mono neg">Date range must be ≤ 1 year.</div>}
          {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
          {q.isPending && <div className="mono muted">LOADING…</div>}
          {q.isSuccess && rows.length === 0 && <div className="mono muted">NO ORDERS MATCH THE FILTERS.</div>}
          {rows.length > 0 && (
            <table className="term-table">
              <thead><tr><th>TIME</th><th>MODE</th><th>DEPLOYMENT</th><th>SYMBOL</th><th>SIDE</th><th>QTY</th><th>STATE</th><th>REASON</th></tr></thead>
              <tbody>
                {rows.map((o) => (
                  <tr key={o.order_id} className={selected === o.order_id ? "active" : ""} style={{ cursor: "pointer" }} onClick={() => setSelected(o.order_id)}>
                    <td className="mono muted">{o.created_at.slice(0, 19).replace("T", " ")}</td>
                    <td><span className={`badge ${o.mode === "live" ? "badge-neg" : "badge-muted"}`}>{(o.mode ?? "?").toUpperCase()}</span></td>
                    <td className="mono muted">{o.deployment_id}</td>
                    <td className="mono">{o.symbol}</td>
                    <td className={`mono ${o.side === "BUY" ? "pos" : "neg"}`}>{o.side}</td>
                    <td className="mono r">{o.filled_qty}/{o.qty}</td>
                    <td className="mono">{o.state}</td>
                    <td className="mono muted">{o.reject_reason ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
      {selected && <OrderDrawer orderId={selected} onClose={() => setSelected("")} />}
    </>
  );
}

function RiskPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const limitsQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const [evType, setEvType] = useUrlState("evtype");
  const eventsQ = useQuery({ queryKey: [...depKeys.risk, "events", evType], queryFn: () => v1.riskEvents({ type: evType || undefined, limit: 50 }), refetchInterval: 10_000 });
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [layers, setLayers] = useState<{ l2: boolean; l3: boolean }>({ l2: false, l3: false });
  const [dialog, setDialog] = useState<"engage" | "release" | null>(null);
  const [limitsConfirm, setLimitsConfirm] = useState(false);

  useEffect(() => {
    if (limitsQ.data) setDraft(Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, limitsQ.data.limits[f.key] ?? ""])));
  }, [limitsQ.data]);

  const refresh = () => { void qc.invalidateQueries({ queryKey: depKeys.risk }); void qc.invalidateQueries({ queryKey: depKeys.list }); };
  const body = () => Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, draft[f.key] === "" ? null : draft[f.key]]));
  const saveM = useMutation({
    mutationFn: () => v1.putRiskLimits(body()),
    onSuccess: () => { showToast("Limits saved (applied at each deployment's next start)", "ok"); setLimitsConfirm(false); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const engageM = useMutation({
    mutationFn: () => {
      const ls = [1, ...(layers.l2 ? [2] : []), ...(layers.l3 ? [3] : [])];
      return v1.engageKillSwitch(reason.trim(), ls.length > 1 ? { layers: ls, confirm: "KILL" } : {});
    },
    onSuccess: () => { showToast("KILL SWITCH ENGAGED — all deployments paused", "err"); setReason(""); setDialog(null); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const releaseM = useMutation({
    mutationFn: () => v1.releaseKillSwitch(reason.trim(), "RELEASE"),
    onSuccess: () => { showToast("Kill switch released — deployments stay paused until resumed", "ok"); setReason(""); setDialog(null); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const ks = limitsQ.data?.kill_switch;
  const events: RiskEvent[] = eventsQ.data?.items ?? [];
  const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;
  const dailyUnset = draft.max_daily_loss === "" && limitsQ.data?.limits.max_daily_loss;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Headroom />
      <div className="panel">
        <div className="panel-head"><span>KILL SWITCH</span>
          <span className={`badge ${ks?.engaged ? "badge-neg" : "badge-pos"}`}>{ks?.engaged ? "ENGAGED" : "OFF"}</span>
        </div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {limitsQ.isError && <ErrorCard err={limitsQ.error} onRetry={() => void limitsQ.refetch()} />}
          {ks?.engaged && <div className="mono neg" style={{ fontSize: "var(--fs-chrome)" }}>since {ks.since} by {ks.actor}: {ks.reason}</div>}
          <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>{lbl("REASON (required, audited)")}
            <input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="why?" />
          </label>
          <div className="mono" style={{ fontSize: "var(--fs-chrome)", display: "flex", gap: 14, flexWrap: "wrap" }}>
            <span>Layer 1 — engine: pause all, flatten intraday (always)</span>
            <label><input type="checkbox" checked={layers.l2} onChange={(e) => setLayers({ ...layers, l2: e.target.checked })} /> Layer 2 — cancel all + close all via broker API</label>
            <label><input type="checkbox" checked={layers.l3} onChange={(e) => setLayers({ ...layers, l3: e.target.checked })} /> Layer 3 — Dhan account kill switch (blocks the account for the day; only when flat)</label>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn btn-neg" disabled={!reason.trim() || Boolean(ks?.engaged) || engageM.isPending} onClick={() => setDialog("engage")}>ENGAGE</button>
            <button className="btn btn-amber" disabled={!reason.trim() || !ks?.engaged || releaseM.isPending} onClick={() => setDialog("release")}>RELEASE</button>
          </div>
          <div className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>
            Release only clears the flag; each deployment must be resumed manually (F1). With live exposure it also needs a clean broker reconciliation.
          </div>
        </div>
      </div>
      {dialog === "engage" && (
        <TypedConfirm title="ENGAGE KILL SWITCH" phrase="KILL" actionLabel="ENGAGE" busy={engageM.isPending} onConfirm={() => engageM.mutate()} onCancel={() => setDialog(null)}>
          <div className="mono" style={{ fontSize: "var(--fs-chrome)", lineHeight: 1.6 }}>
            Layer 1: every deployment pauses, new entries are blocked and intraday positions are flattened.<br />
            {layers.l2 && <>Layer 2: all working broker orders are cancelled and all broker positions closed.<br /></>}
            {layers.l3 && <span className="neg">Layer 3: the Dhan account kill switch is activated — trading is disabled for the rest of the day.<br /></span>}
            Reason: {reason}
          </div>
        </TypedConfirm>
      )}
      {dialog === "release" && (
        <TypedConfirm title="RELEASE KILL SWITCH" phrase="RELEASE" actionLabel="RELEASE" danger={false} busy={releaseM.isPending} onConfirm={() => releaseM.mutate()} onCancel={() => setDialog(null)}>
          <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>Deployments stay paused. Recorded in the audit log with this reason: {reason}</div>
        </TypedConfirm>
      )}

      <div className="panel">
        <div className="panel-head"><span>GLOBAL LIMITS</span>
          <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{limitsQ.data?.usage.active_deployments ?? 0} active deployments · ₹{limitsQ.data?.usage.committed_capital ?? "0"} committed · updated {limitsQ.data?.updated_at ?? "never"}</span>
        </div>
        <div className="panel-body">
          <div className="config-form-grid">
            {LIMIT_FIELDS.map((f) => (
              <label key={f.key} style={{ display: "flex", flexDirection: "column", gap: 3 }}>{lbl(f.label)}
                <input className="input" inputMode="decimal" value={draft[f.key] ?? ""} placeholder="no limit" onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })} />
              </label>
            ))}
          </div>
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-amber" disabled={saveM.isPending} onClick={() => (dailyUnset ? setLimitsConfirm(true) : saveM.mutate())}>SAVE LIMITS</button>
            <span className="muted mono" style={{ fontSize: "var(--fs-micro)", marginLeft: 10 }}>applied when a deployment starts; the tighter of global and per-deployment caps wins</span>
          </div>
        </div>
      </div>
      {limitsConfirm && (
        <TypedConfirm title="REMOVE DAILY LOSS LIMIT" phrase="REMOVE" actionLabel="SAVE WITHOUT LIMIT" busy={saveM.isPending} onConfirm={() => saveM.mutate()} onCancel={() => setLimitsConfirm(false)}>
          <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>Live deployments cannot start without a global max daily loss.</div>
        </TypedConfirm>
      )}

      <div className="panel">
        <div className="panel-head"><span>RISK EVENTS</span>
          <div style={{ display: "flex", gap: 6 }}>
            <select className="select" aria-label="event type" value={evType} onChange={(e) => setEvType(e.target.value)}>
              <option value="">ALL</option><option value="kill_switch">KILL SWITCH</option><option value="limit_breach">LIMIT BREACH</option><option value="risk_reject">RISK REJECT</option>
            </select>
            <button className="btn btn-xs" disabled={events.length === 0} onClick={() => download("risk-events.csv", csv(events as unknown as Record<string, unknown>[]))}>EXPORT CSV</button>
          </div>
        </div>
        <div className="panel-body" style={{ overflow: "auto", maxHeight: 240 }}>
          {eventsQ.isError && <ErrorCard err={eventsQ.error} onRetry={() => void eventsQ.refetch()} />}
          {eventsQ.isSuccess && events.length === 0 && <div className="mono muted">NO RISK EVENTS — GOOD DAY.</div>}
          {events.map((e) => (
            <div key={e.event_id} className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              <span className="muted">{e.ts.slice(0, 19)}</span>{" "}
              <span className={e.type === "kill_switch" ? "neg" : "amber"}>{e.type === "kill_switch" ? `KILL ${e.action.toUpperCase()}` : e.type === "limit_breach" ? "LIMIT BREACH" : "RISK REJECT"}</span>{" "}
              {e.deployment_id ? `${e.deployment_id} ` : ""}{e.symbol ?? ""} — {e.reason} <span className="muted">({e.actor})</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function BlotterRiskView() {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <RiskPanel />
      <Blotter />
    </div>
  );
}
