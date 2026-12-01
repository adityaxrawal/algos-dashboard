import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, RefreshCw, ShieldCheck } from "lucide-react";
import { api, formatError } from "../api/client";
import { v1, type BrokerStatus } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { ReconciliationPanel } from "./broker/ReconciliationPanel";

/**
 * Broker connection (DASHBOARD_SPEC page 1): token status/expiry, renewal,
 * static-IP whitelist, API health, pre-flight. Credentials are write-only —
 * values are never read back, rendered or logged.
 */

function tokenBadge(st: BrokerStatus | undefined) {
  if (!st || !st.credentials_configured) return <span className="badge badge-neg">NO CREDENTIALS</span>;
  if (!st.token.valid) return <span className="badge badge-neg">TOKEN EXPIRED / UNKNOWN</span>;
  const hours = st.token.hours_until_expiry ?? 999;
  if (hours <= 1) return <span className="badge badge-neg">TOKEN EXPIRES SOON</span>;
  if (hours <= 6) return <span className="badge badge-amber">TOKEN {hours.toFixed(1)}H LEFT</span>;
  return <span className="badge badge-pos">TOKEN VALID</span>;
}

export function BrokerView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [clientId, setClientId] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [requireStaticIp, setRequireStaticIp] = useState(true);

  const statusQ = useQuery({
    queryKey: ["v1", "broker-status"],
    queryFn: () => v1.brokerStatus(),
    refetchInterval: 60_000,
  });
  const ipQ = useQuery({ queryKey: ["v1", "ip-status"], queryFn: v1.ipStatus, refetchInterval: 120_000 });
  const preflightQ = useQuery({
    queryKey: ["v1", "ops-preflight", requireStaticIp],
    queryFn: () => api.opsPreflight(requireStaticIp),
  });

  const statusM = useMutation({
    mutationFn: () => v1.brokerStatus(true),
    onSuccess: (st) => { qc.setQueryData(["v1", "broker-status"], st); showToast("Broker status refreshed", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const renewM = useMutation({
    mutationFn: () => v1.renewToken(),
    onSuccess: (st) => {
      qc.setQueryData(["v1", "broker-status"], st);
      showToast(st.token.valid ? `Token valid until ${st.token.validity ?? "?"}` : "Token NOT valid — generate a new one on web.dhan.co", st.token.valid ? "ok" : "err");
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const storeM = useMutation({
    mutationFn: () => v1.putCredentials({ client_id: clientId.trim(), access_token: accessToken.trim() }),
    onSuccess: () => {
      setClientId("");
      setAccessToken("");
      showToast("Credentials stored (write-only) and applied", "ok");
      void statusQ.refetch();
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  const st = statusQ.data;
  const ip = ipQ.data;
  const pf = preflightQ.data;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <ReconciliationPanel />
      {/* connection status */}
      <div className="panel">
        <div className="panel-head">
          <span>DX CONNECTION</span>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            {tokenBadge(st)}
            <button className="btn btn-xs" disabled={statusM.isPending} onClick={() => statusM.mutate()}>
              <RefreshCw size={11} /> REFRESH
            </button>
            <button className="btn btn-xs btn-amber" disabled={renewM.isPending} onClick={() => renewM.mutate()}>
              <KeyRound size={11} /> RENEW / REVALIDATE
            </button>
          </div>
        </div>
        <div className="panel-body">
          {statusQ.isPending && <div className="mono muted">LOADING…</div>}
          {statusQ.isError && <ErrorCard err={statusQ.error} onRetry={() => void statusQ.refetch()} />}
          {st && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <div className="kpi-box">
                <div className="kpi-label">CLIENT ID</div>
                <div className="kpi-val">{st.credentials_configured ? st.client_id_masked : "—"}</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">TOKEN VALIDITY (IST)</div>
                <div className="kpi-val">{st.token.validity ?? "—"}</div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">EXPIRES IN</div>
                <div className="kpi-val">
                  {st.token.hours_until_expiry !== undefined ? `${st.token.hours_until_expiry.toFixed(1)} h` : "—"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">DATA PLAN</div>
                <div className={`kpi-val ${st.data_plan.active ? "pos" : "neg"}`}>
                  {st.data_plan.active ? "ACTIVE" : "INACTIVE"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">API HEALTH</div>
                <div className={`kpi-val ${st.api_health.reachable ? "pos" : "neg"}`}>
                  {st.api_health.reachable ? "REACHABLE" : "UNREACHABLE"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">CHECKED</div>
                <div className="kpi-val" style={{ fontSize: "var(--fs-chrome)" }}>{st.checked_at}</div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* credentials — write-only */}
      <div className="panel">
        <div className="panel-head">
          <span>CREDENTIALS (WRITE-ONLY)</span>
          <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>
            stored in .env · never displayed · Dhan has no renew API — paste a fresh token from web.dhan.co
          </span>
        </div>
        <div className="panel-body" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
          <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
            DHAN CLIENT ID
            <input
              className="input"
              type="password"
              autoComplete="off"
              placeholder="client id"
              value={clientId}
              onChange={(e) => setClientId(e.target.value)}
              style={{ display: "block", width: 220 }}
            />
          </label>
          <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
            ACCESS TOKEN
            <input
              className="input"
              type="password"
              autoComplete="off"
              placeholder="access token"
              value={accessToken}
              onChange={(e) => setAccessToken(e.target.value)}
              style={{ display: "block", width: 340 }}
            />
          </label>
          <button
            className="btn btn-amber"
            disabled={storeM.isPending || !clientId.trim() || !accessToken.trim()}
            onClick={() => storeM.mutate()}
          >
            <ShieldCheck size={11} /> STORE CREDENTIALS
          </button>
        </div>
      </div>

      {/* static IP */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-head">
            <span>STATIC IP WHITELIST</span>
            <button className="btn btn-xs" onClick={() => void ipQ.refetch()}><RefreshCw size={11} /></button>
          </div>
          <div className="panel-body">
            {ipQ.isPending && <div className="mono muted">CHECKING…</div>}
            {ipQ.isError && <ErrorCard err={ipQ.error} onRetry={() => void ipQ.refetch()} />}
            {ip && (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <span className={`badge ${ip.whitelisted === true ? "badge-pos" : ip.whitelisted === false ? "badge-neg" : "badge-amber"}`}>
                    {ip.whitelisted === true ? "WHITELISTED" : ip.whitelisted === false ? "NOT WHITELISTED" : "UNKNOWN"}
                  </span>
                  <span className="mono">current: {ip.current_ip ?? "unknown"}</span>
                </div>
                <div className="mono muted" style={{ fontSize: "var(--fs-chrome)" }}>
                  registered: {ip.registered_ips.length ? ip.registered_ips.join(", ") : "none"}
                </div>
                <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>{ip.note}</div>
              </div>
            )}
          </div>
        </div>

        {/* pre-flight (legacy bridge endpoint) */}
        <div className="panel">
          <div className="panel-head">
            <span>PRE-FLIGHT</span>
            <label className="mono" style={{ fontSize: "var(--fs-micro)", display: "flex", gap: 6, alignItems: "center" }}>
              <input type="checkbox" checked={requireStaticIp} onChange={(e) => setRequireStaticIp(e.target.checked)} />
              REQUIRE STATIC IP
            </label>
          </div>
          <div className="panel-body">
            {preflightQ.isPending && <div className="mono muted">RUNNING…</div>}
            {preflightQ.isError && <ErrorCard err={preflightQ.error} onRetry={() => void preflightQ.refetch()} />}
            {pf && (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <span className={`badge ${pf.passed ? "badge-pos" : "badge-neg"}`}>
                  {pf.passed ? "READY FOR LIVE" : "NOT READY"}
                </span>
                {Object.entries(pf.checks as Record<string, boolean>).map(([k, ok]) => (
                  <div key={k} className="mono" style={{ fontSize: "var(--fs-chrome)" }}>
                    <span className={ok ? "pos" : "neg"}>{ok ? "✓" : "✗"}</span> {k}
                  </div>
                ))}
                {(pf.blockers ?? []).map((b: string) => (
                  <div key={b} className="mono neg" style={{ fontSize: "var(--fs-micro)" }}>BLOCKER: {b}</div>
                ))}
                {(pf.warnings ?? []).map((w: string) => (
                  <div key={w} className="mono amber" style={{ fontSize: "var(--fs-micro)" }}>WARN: {w}</div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
