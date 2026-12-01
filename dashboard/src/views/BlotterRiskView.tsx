import { useEffect, useMemo, useState } from "react";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/client";
import { v1, type DeploymentOrder } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { depKeys } from "../hooks/useDeploymentStream";
import { useTerminalStore } from "../store/terminalStore";

/**
 * Blotter & Risk (F5) — DASHBOARD_SPEC §9/§10 on DEP-08/09, RSK-01..05.
 * Orders/positions are per paper deployment (the unified ORD-01 endpoint is not built yet),
 * merged client-side across deployments.
 */

type Row = DeploymentOrder & { deployment_id: string };

const LIMIT_FIELDS: { key: "max_daily_loss" | "max_open_positions" | "max_orders_per_day" | "max_position_value"; label: string }[] = [
  { key: "max_daily_loss", label: "MAX DAILY LOSS ₹" },
  { key: "max_open_positions", label: "MAX OPEN POSITIONS" },
  { key: "max_orders_per_day", label: "MAX ORDERS / DAY" },
  { key: "max_position_value", label: "MAX POSITION VALUE ₹" },
];

function Blotter() {
  const [filter, setFilter] = useState("all");
  const [stateFilter, setStateFilter] = useState("");
  const depsQ = useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ mode: "paper", limit: 100 }), refetchInterval: 10_000 });
  const deps = depsQ.data?.items ?? [];
  const targets = filter === "all" ? deps : deps.filter((d) => d.deployment_id === filter);

  const orderQs = useQueries({
    queries: targets.map((d) => ({
      queryKey: depKeys.orders(d.deployment_id),
      queryFn: () => v1.deploymentOrders(d.deployment_id, { limit: 100 }),
      refetchInterval: 15_000,
    })),
  });
  const posQs = useQueries({
    queries: targets.map((d) => ({
      queryKey: depKeys.positions(d.deployment_id),
      queryFn: () => v1.deploymentPositions(d.deployment_id),
      refetchInterval: 15_000,
    })),
  });

  const rows: Row[] = useMemo(() => {
    const all: Row[] = [];
    orderQs.forEach((q, i) => (q.data?.items ?? []).forEach((o) => all.push({ ...o, deployment_id: targets[i].deployment_id })));
    return all
      .filter((r) => !stateFilter || r.state === stateFilter)
      .sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderQs.map((q) => q.dataUpdatedAt).join(","), targets.length, stateFilter]);

  const positions = posQs.flatMap((q, i) => (q.data?.items ?? []).map((p) => ({ ...p, deployment_id: targets[i].deployment_id })));
  const firstError = [...orderQs, ...posQs].find((q) => q.isError);

  return (
    <div className="panel">
      <div className="panel-head">
        <span>BLOTTER (PAPER)</span>
        <div style={{ display: "flex", gap: 6 }}>
          <select className="select" value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">ALL DEPLOYMENTS</option>
            {deps.map((d) => <option key={d.deployment_id} value={d.deployment_id}>{d.strategy_id} · {d.deployment_id}</option>)}
          </select>
          <select className="select" value={stateFilter} onChange={(e) => setStateFilter(e.target.value)}>
            <option value="">ANY STATE</option>
            {["submitted", "filled", "rejected"].map((s) => <option key={s} value={s}>{s.toUpperCase()}</option>)}
          </select>
        </div>
      </div>
      <div className="panel-body" style={{ overflow: "auto", maxHeight: 360 }}>
        {depsQ.isError && <ErrorCard err={depsQ.error} onRetry={() => void depsQ.refetch()} />}
        {firstError && <ErrorCard err={firstError.error} onRetry={() => void firstError.refetch()} />}
        {depsQ.isSuccess && deps.length === 0 && <div className="mono muted">NO DEPLOYMENTS.</div>}
        {positions.length > 0 && (
          <table className="term-table" style={{ marginBottom: 10 }}>
            <thead><tr><th>DEPLOYMENT</th><th>SYMBOL</th><th>QTY</th><th>AVG</th></tr></thead>
            <tbody>
              {positions.map((p) => (
                <tr key={`${p.deployment_id}:${p.symbol}`}>
                  <td className="mono muted">{p.deployment_id}</td><td className="mono">{p.symbol}</td>
                  <td className="mono r">{p.qty}</td><td className="mono r">{p.avg_price}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {deps.length > 0 && rows.length === 0 && <div className="mono muted">NO ORDERS.</div>}
        {rows.length > 0 && (
          <table className="term-table">
            <thead><tr><th>TIME</th><th>DEPLOYMENT</th><th>SYMBOL</th><th>SIDE</th><th>QTY</th><th>STATE</th><th>FILL</th><th>COSTS</th><th>REASON</th></tr></thead>
            <tbody>
              {rows.map((o) => {
                const f = o.fills[0];
                const costs = f ? Object.entries(f.costs).filter(([, v]) => Number(v) !== 0) : [];
                return (
                  <tr key={o.order_id}>
                    <td className="mono muted">{o.created_at.slice(11, 19)}</td>
                    <td className="mono muted">{o.deployment_id}</td>
                    <td className="mono">{o.symbol}</td>
                    <td className={`mono ${o.side === "BUY" ? "pos" : "neg"}`}>{o.side}</td>
                    <td className="mono r">{o.filled_qty}/{o.qty}</td>
                    <td className="mono">{o.state}</td>
                    <td className="mono r">{f?.price ?? "—"}</td>
                    <td className="mono">{costs.length ? costs.map(([k, v]) => `${k} ${v}`).join(" · ") : "—"}</td>
                    <td className="mono muted">{o.reject_reason ?? ""}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function RiskPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const limitsQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const eventsQ = useQuery({ queryKey: [...depKeys.risk, "events"], queryFn: () => v1.riskEvents({ limit: 50 }), refetchInterval: 10_000 });
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");

  useEffect(() => {
    if (limitsQ.data) {
      setDraft(Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, limitsQ.data.limits[f.key] ?? ""])));
    }
  }, [limitsQ.data]);

  const refresh = () => void qc.invalidateQueries({ queryKey: depKeys.risk });
  const saveM = useMutation({
    mutationFn: () => v1.putRiskLimits(Object.fromEntries(LIMIT_FIELDS.map((f) => [f.key, draft[f.key] === "" ? null : draft[f.key]]))),
    onSuccess: () => { showToast("Limits saved (applied at each deployment's next start)", "ok"); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const engageM = useMutation({
    mutationFn: () => v1.engageKillSwitch(reason.trim()),
    onSuccess: () => { showToast("KILL SWITCH ENGAGED — all deployments paused", "err"); setReason(""); refresh(); void qc.invalidateQueries({ queryKey: depKeys.list }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const releaseM = useMutation({
    mutationFn: () => v1.releaseKillSwitch(reason.trim()),
    onSuccess: () => { showToast("Kill switch released — deployments stay paused until resumed", "ok"); setReason(""); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const ks = limitsQ.data?.kill_switch;
  const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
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
          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn btn-neg" disabled={!reason.trim() || Boolean(ks?.engaged) || engageM.isPending}
              onClick={() => { if (window.confirm("Pause ALL deployments, flatten intraday positions and block starts?")) engageM.mutate(); }}>
              ENGAGE
            </button>
            <button className="btn btn-amber" disabled={!reason.trim() || !ks?.engaged || releaseM.isPending} onClick={() => releaseM.mutate()}>
              RELEASE
            </button>
          </div>
          <div className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>
            Release only clears the flag; each deployment must be resumed manually (F1).
          </div>
        </div>
      </div>

      <div className="panel">
        <div className="panel-head"><span>GLOBAL LIMITS</span>
          <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{limitsQ.data?.usage.active_deployments ?? 0} active deployments</span>
        </div>
        <div className="panel-body">
          <div className="config-form-grid">
            {LIMIT_FIELDS.map((f) => (
              <label key={f.key} style={{ display: "flex", flexDirection: "column", gap: 3 }}>{lbl(f.label)}
                <input className="input" inputMode="decimal" value={draft[f.key] ?? ""} placeholder="no limit"
                  onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })} />
              </label>
            ))}
          </div>
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-amber" disabled={saveM.isPending} onClick={() => saveM.mutate()}>SAVE LIMITS</button>
            <span className="muted mono" style={{ fontSize: "var(--fs-micro)", marginLeft: 10 }}>
              applied when a deployment starts; the tighter of global and per-deployment caps wins
            </span>
          </div>
        </div>
      </div>

      <div className="panel">
        <div className="panel-head"><span>RISK EVENTS</span></div>
        <div className="panel-body" style={{ overflow: "auto", maxHeight: 240 }}>
          {eventsQ.isError && <ErrorCard err={eventsQ.error} onRetry={() => void eventsQ.refetch()} />}
          {eventsQ.data?.items.length === 0 && <div className="mono muted">NO RISK EVENTS.</div>}
          {eventsQ.data?.items.map((e) => (
            <div key={e.event_id} className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              <span className="muted">{e.ts.slice(0, 19)}</span>{" "}
              <span className={e.type === "kill_switch" ? "neg" : "amber"}>{e.type === "kill_switch" ? `KILL ${e.action.toUpperCase()}` : "RISK REJECT"}</span>{" "}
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
