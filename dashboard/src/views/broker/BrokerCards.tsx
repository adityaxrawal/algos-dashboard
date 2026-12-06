import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, RefreshCw, ShieldCheck } from "lucide-react";
import { api } from "../../api/client";
import { formatError } from "../../api/errors";
import { v1, type BrokerStatus } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { HCell } from "../../components/ui";
import { Loading } from "../../components/ui/States";
import { useTerminalStore } from "../../store/terminalStore";

function validTokenBadge(hours: number | undefined) {
  const h = hours ?? 999;
  if (h <= 1) return <span className="badge badge-neg">TOKEN EXPIRES SOON</span>;
  if (h <= 6) return <span className="badge badge-amber">TOKEN {h.toFixed(1)}H LEFT</span>;
  return <span className="badge badge-pos">TOKEN VALID</span>;
}

function tokenBadge(st: BrokerStatus | undefined) {
  if (!st?.credentials_configured) return <span className="badge badge-neg">NO CREDENTIALS</span>;
  if (!st.token.valid) return <span className="badge badge-neg">TOKEN EXPIRED / UNKNOWN</span>;
  return validTokenBadge(st.token.hours_until_expiry);
}

function StatusKpiBox({ label, ok, trueText, falseText }: { label: string; ok: boolean; trueText: string; falseText: string }) {
  const cls = ok ? "pos" : "neg";
  const text = ok ? trueText : falseText;
  return <div className="kpi-box"><div className="kpi-label">{label}</div><div className={`kpi-val ${cls}`}>{text}</div></div>;
}

function connectionKpiMeta(st: BrokerStatus) {
  return {
    clientId: st.credentials_configured ? st.client_id_masked : "—",
    validity: st.token.validity ?? "—",
    expiryText: st.token.hours_until_expiry !== undefined ? `${st.token.hours_until_expiry.toFixed(1)} h` : "—",
  };
}

function ConnectionKpis({ st }: { st: BrokerStatus }) {
  const m = connectionKpiMeta(st);
  return (
    <div className="u-d-flex u-gap-8px u-fw-wrap">
      <div className="kpi-box"><div className="kpi-label">CLIENT ID</div><div className="kpi-val">{m.clientId}</div></div>
      <div className="kpi-box"><div className="kpi-label">TOKEN VALIDITY (IST)</div><div className="kpi-val">{m.validity}</div></div>
      <div className="kpi-box"><div className="kpi-label">EXPIRES IN</div><div className="kpi-val">{m.expiryText}</div></div>
      <StatusKpiBox label="DATA PLAN" ok={st.data_plan.active} trueText="ACTIVE" falseText="INACTIVE" />
      <StatusKpiBox label="API HEALTH" ok={st.api_health.reachable} trueText="REACHABLE" falseText="UNREACHABLE" />
      <div className="kpi-box"><div className="kpi-label">CHECKED</div><div className="kpi-val fs-chrome">{st.checked_at}</div></div>
    </div>
  );
}

export function ConnectionStatusCard() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const statusQ = useQuery({ queryKey: ["v1", "broker-status"], queryFn: () => v1.brokerStatus(), refetchInterval: 60_000 });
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

  return (
    <HCell span={8}>
      <div className="panel">
        <div className="panel-head">
          <span>DX CONNECTION</span>
          <div className="row">
            {tokenBadge(statusQ.data)}
            <button className="btn btn-xs" disabled={statusM.isPending} onClick={() => statusM.mutate()}><RefreshCw size={11} /> REFRESH</button>
            <button className="btn btn-xs btn-amber" disabled={renewM.isPending} onClick={() => renewM.mutate()}><KeyRound size={11} /> RENEW / REVALIDATE</button>
          </div>
        </div>
        <div className="panel-body">
          {statusQ.isPending && <Loading />}
          {statusQ.isError && <ErrorCard err={statusQ.error} onRetry={() => void statusQ.refetch()} />}
          {statusQ.data && <ConnectionKpis st={statusQ.data} />}
        </div>
      </div>
    </HCell>
  );
}

function PreflightCheckLine({ name, ok }: { name: string; ok: boolean }) {
  const cls = ok ? "pos" : "neg";
  const mark = ok ? "✓" : "✗";
  return <div className="mono fs-chrome"><span className={cls}>{mark}</span> {name}</div>;
}

function PreflightMessages({ blockers, warnings }: { blockers?: string[]; warnings?: string[] }) {
  return (
    <>
      {(blockers ?? []).map((b) => <div key={b} className="mono neg fs-micro">BLOCKER: {b}</div>)}
      {(warnings ?? []).map((w) => <div key={w} className="mono amber fs-micro">WARN: {w}</div>)}
    </>
  );
}

function PreflightBody({ pf }: { pf: Awaited<ReturnType<typeof api.opsPreflight>> }) {
  const badgeCls = pf.passed ? "badge-pos" : "badge-neg";
  const badgeLabel = pf.passed ? "READY FOR LIVE" : "NOT READY";
  return (
    <div className="u-d-flex u-fd-column u-gap-6px">
      <span className={`badge ${badgeCls}`}>{badgeLabel}</span>
      {Object.entries(pf.checks as Record<string, boolean>).map(([k, ok]) => (
        <PreflightCheckLine key={k} name={k} ok={ok} />
      ))}
      <PreflightMessages blockers={pf.blockers} warnings={pf.warnings} />
    </div>
  );
}

export function PreflightCard() {
  const [requireStaticIp, setRequireStaticIp] = useState(true);
  const preflightQ = useQuery({ queryKey: ["v1", "ops-preflight", requireStaticIp], queryFn: () => api.opsPreflight(requireStaticIp) });
  return (
    <HCell span={4}>
      <div className="panel">
        <div className="panel-head">
          <span>PRE-FLIGHT</span>
          <label className="mono u-fs-micro u-d-flex u-gap-6px u-ai-center">
            <input type="checkbox" checked={requireStaticIp} onChange={(e) => setRequireStaticIp(e.target.checked)} />
            REQUIRE STATIC IP
          </label>
        </div>
        <div className="panel-body">
          {preflightQ.isPending && <div className="mono muted">RUNNING…</div>}
          {preflightQ.isError && <ErrorCard err={preflightQ.error} onRetry={() => void preflightQ.refetch()} />}
          {preflightQ.data && <PreflightBody pf={preflightQ.data} />}
        </div>
      </div>
    </HCell>
  );
}

export function CredentialsCard() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [clientId, setClientId] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const storeM = useMutation({
    mutationFn: () => v1.putCredentials({ client_id: clientId.trim(), access_token: accessToken.trim() }),
    onSuccess: () => {
      setClientId("");
      setAccessToken("");
      showToast("Credentials stored (write-only) and applied", "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "broker-status"] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });

  return (
    <HCell span={7}>
      <div className="panel">
        <div className="panel-head">
          <span>CREDENTIALS (WRITE-ONLY)</span>
          <span className="muted mono fs-micro">stored in .env · never displayed · Dhan has no renew API — paste a fresh token from web.dhan.co</span>
        </div>
        <div className="panel-body u-d-flex u-gap-8px u-fw-wrap u-ai-flex-end">
          <label className="mono fs-micro">
            DHAN CLIENT ID
            <input className="input u-d-block u-w-220px" type="password" autoComplete="off" placeholder="client id" value={clientId} onChange={(e) => setClientId(e.target.value)} />
          </label>
          <label className="mono fs-micro">
            ACCESS TOKEN
            <input className="input u-d-block u-w-340px" type="password" autoComplete="off" placeholder="access token" value={accessToken} onChange={(e) => setAccessToken(e.target.value)} />
          </label>
          <button className="btn btn-amber" disabled={storeM.isPending || !clientId.trim() || !accessToken.trim()} onClick={() => storeM.mutate()}>
            <ShieldCheck size={11} /> STORE CREDENTIALS
          </button>
        </div>
      </div>
    </HCell>
  );
}

function ipWhitelistBadge(whitelisted: boolean | null | undefined): [string, string] {
  if (whitelisted === true) return ["badge-pos", "WHITELISTED"];
  if (whitelisted === false) return ["badge-neg", "NOT WHITELISTED"];
  return ["badge-amber", "UNKNOWN"];
}

function StaticIpDetails({ ip }: { ip: Awaited<ReturnType<typeof v1.ipStatus>> }) {
  const badge = ipWhitelistBadge(ip.whitelisted);
  const regText = ip.registered_ips.length ? ip.registered_ips.join(", ") : "none";
  return (
    <div className="u-d-flex u-fd-column u-gap-6px">
      <div className="u-d-flex u-gap-8px u-ai-center">
        <span className={`badge ${badge[0]}`}>{badge[1]}</span>
        <span className="mono">current: {ip.current_ip ?? "unknown"}</span>
      </div>
      <div className="mono muted fs-chrome">registered: {regText}</div>
      <div className="mono muted fs-micro">{ip.note}</div>
    </div>
  );
}

function StaticIpBody({
  ipQ,
}: {
  ipQ: { isPending: boolean; isError: boolean; error: unknown; data?: Awaited<ReturnType<typeof v1.ipStatus>>; refetch: () => Promise<unknown> };
}) {
  if (ipQ.isPending) return <div className="mono muted">CHECKING…</div>;
  if (ipQ.isError) return <ErrorCard err={ipQ.error} onRetry={() => void ipQ.refetch()} />;
  if (!ipQ.data) return null;
  return <StaticIpDetails ip={ipQ.data} />;
}

export function StaticIpCard() {
  const ipQ = useQuery({ queryKey: ["v1", "ip-status"], queryFn: v1.ipStatus, refetchInterval: 120_000 });
  return (
    <HCell span={5}>
      <div className="panel">
        <div className="panel-head">
          <span>STATIC IP WHITELIST</span>
          <button className="btn btn-xs" onClick={() => void ipQ.refetch()}><RefreshCw size={11} /></button>
        </div>
        <div className="panel-body">
          <StaticIpBody ipQ={ipQ} />
        </div>
      </div>
    </HCell>
  );
}
