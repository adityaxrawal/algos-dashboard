import { useEffect, useState } from "react";
import { Mail, RefreshCw, ShieldCheck } from "lucide-react";
import { api } from "../api/client";
import { useTerminalStore } from "../store/terminalStore";
import type {
  AuditLogRowDTO,
  OutboxAlertDTO,
  ReconcileResultDTO,
  SanitizedSettingsDTO,
  StrategySpecDTO,
} from "../types/terminal";
import { fmtINR } from "../utils/format";

export function SettingsView() {
  const { showToast } = useTerminalStore();
  const [settings, setSettings] = useState<SanitizedSettingsDTO | null>(null);
  const [alerts, setAlerts] = useState<OutboxAlertDTO[]>([]);
  const [audit, setAudit] = useState<AuditLogRowDTO[]>([]);
  const [specs, setSpecs] = useState<Record<string, StrategySpecDTO>>({});
  const [testRecipient, setTestRecipient] = useState("");
  const [actualTotal, setActualTotal] = useState("");
  const [actualStt, setActualStt] = useState("");
  const [reconcileRes, setReconcileRes] = useState<ReconcileResultDTO | null>(null);
  const [preflight, setPreflight] = useState<Record<string, unknown> | null>(null);

  const loadAll = async () => {
    const [s, al, au, sp, pf] = await Promise.allSettled([
      api.settings(),
      api.alerts(undefined, 50),
      api.auditLog(50),
      api.strategySpecs(),
      api.opsPreflight(false),
    ]);
    if (s.status === "fulfilled") setSettings(s.value);
    if (al.status === "fulfilled") setAlerts(al.value);
    if (au.status === "fulfilled") setAudit(au.value);
    if (sp.status === "fulfilled") setSpecs(sp.value);
    if (pf.status === "fulfilled") setPreflight(pf.value);
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleTestEmail = async () => {
    try {
      await api.sendTestEmail(testRecipient.trim() || undefined);
      showToast("Test SMTP alert sent via Gmail STARTTLS", "ok");
      await loadAll();
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
      await loadAll();
    }
  };

  const handleReconcile = async () => {
    try {
      const actual: Record<string, number> = {};
      if (actualTotal) actual.total = Number(actualTotal);
      if (actualStt) actual.stt = Number(actualStt);
      const res = await api.reconcileContractNote("journal", actual);
      setReconcileRes(res);
      showToast(`Reconciled journal charges (diff ${fmtINR(res.total_diff_inr)})`, "info");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="grid-2">
        {/* Security, Credentials Status & Gmail SMTP Test */}
        <div className="panel">
          <div className="panel-head">
            <span>SECURITY &amp; CREDENTIALS STATUS (MASKED)</span>
            <button className="btn btn-xs" onClick={loadAll}>
              <RefreshCw size={10} /> REFRESH
            </button>
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className="kpi-strip">
              <div className="kpi-box">
                <div className="kpi-label">DHAN API</div>
                <div className={`kpi-val ${settings?.dhan_credentials_configured ? "pos" : "neg"}`}>
                  {settings?.dhan_credentials_configured ? settings.dhan_client_id_masked : "MISSING"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">LIVE TRADING</div>
                <div className={`kpi-val ${settings?.live_trading_enabled ? "amber" : "muted"}`}>
                  {settings?.live_trading_enabled ? "ENABLED" : "LOCKED"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">GMAIL SMTP</div>
                <div className={`kpi-val ${settings?.smtp_configured ? "pos" : "muted"}`}>
                  {settings?.smtp_configured ? "READY" : "UNCONFIGURED"}
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">API TOKEN</div>
                <div className="kpi-val cyan">{settings?.api_token_required ? "ENFORCED" : "LOCALHOST"}</div>
              </div>
            </div>

            <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
              <input
                className="term-input"
                placeholder={settings?.smtp_recipients?.[0] || "Optional override recipient email"}
                value={testRecipient}
                onChange={(e) => setTestRecipient(e.target.value)}
                style={{ flex: 1 }}
              />
              <button className="btn btn-amber btn-xs" onClick={handleTestEmail}>
                <Mail size={12} /> SEND TEST EMAIL
              </button>
              <button
                className="btn btn-xs"
                onClick={async () => {
                  try {
                    const res = await api.opsBackup();
                    const ok = (res.restore_check as { passed?: boolean } | undefined)?.passed;
                    showToast(`Backup snapshot verified=${String(ok)}`, ok ? "ok" : "err");
                    await loadAll();
                  } catch (err) {
                    showToast(err instanceof Error ? err.message : String(err), "err");
                  }
                }}
              >
                RUN BACKUP DRILL
              </button>
            </div>
            {preflight && (
              <div className="mono" style={{ fontSize: 11 }}>
                Live Preflight:{" "}
                <span className={preflight.passed ? "pos" : "neg"}>
                  {preflight.passed ? "READY" : `BLOCKED (${((preflight.blockers as string[]) || []).length})`}
                </span>{" "}
                · Token: {String(preflight.token_validity || "—")}
              </div>
            )}
          </div>
        </div>

        {/* Contract-Note Cost Reconciliation */}
        <div className="panel">
          <div className="panel-head">
            <span>CONTRACT-NOTE RECONCILIATION (JOURNAL vs ACTUAL)</span>
            <button className="btn btn-xs btn-amber" onClick={handleReconcile}>
              <ShieldCheck size={10} /> RECONCILE
            </button>
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div style={{ display: "flex", gap: 6 }}>
              <input
                className="term-input"
                type="number"
                placeholder="Actual STT (INR)"
                value={actualStt}
                onChange={(e) => setActualStt(e.target.value)}
                style={{ flex: 1 }}
              />
              <input
                className="term-input"
                type="number"
                placeholder="Actual Total Charges (INR)"
                value={actualTotal}
                onChange={(e) => setActualTotal(e.target.value)}
                style={{ flex: 1 }}
              />
            </div>
            {reconcileRes && (
              <div className="mono" style={{ fontSize: 11 }}>
                Modelled: <b>{fmtINR(reconcileRes.modelled_total_inr)}</b> · Actual:{" "}
                <b>{fmtINR(reconcileRes.actual_total_inr)}</b> · Diff:{" "}
                <span className={Math.abs(reconcileRes.total_diff_inr) > 5 ? "neg" : "pos"}>
                  {fmtINR(reconcileRes.total_diff_inr)}
                </span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Strategy Specs Matrix */}
      <div className="panel">
        <div className="panel-head">
          <span>DECLARATIVE STRATEGY SPECIFICATIONS (S1–S5)</span>
        </div>
        <div className="table-wrap" style={{ maxHeight: 190 }}>
          <table className="term-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>TIMEFRAME</th>
                <th>OVERNIGHT</th>
                <th>INSTRUMENTS</th>
                <th>HYPOTHESIS</th>
              </tr>
            </thead>
            <tbody>
              {Object.values(specs).map((sp) => (
                <tr key={sp.strategy_id}>
                  <td className="amber">{sp.strategy_id}</td>
                  <td>{sp.timeframe}</td>
                  <td>{sp.allows_overnight ? "YES (<=5d/7d)" : "NO (MIS)"}</td>
                  <td className="cyan">{sp.supported_instruments.join(", ")}</td>
                  <td className="muted">{sp.hypothesis}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="grid-2">
        {/* Durable Email Outbox */}
        <div className="panel">
          <div className="panel-head">
            <span>EMAIL ALERTS OUTBOX ({alerts.length})</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 220 }}>
            <table className="term-table">
              <thead>
                <tr>
                  <th>CREATED</th>
                  <th>SEV</th>
                  <th>STATUS</th>
                  <th>ATTEMPTS</th>
                  <th>SUBJECT</th>
                </tr>
              </thead>
              <tbody>
                {alerts.length === 0 ? (
                  <tr><td colSpan={5} className="c muted">NO OUTBOX ALERTS</td></tr>
                ) : (
                  alerts.map((a) => (
                    <tr key={a.alert_id}>
                      <td className="muted">{a.created_at.slice(0, 19)}</td>
                      <td>{a.severity}</td>
                      <td>
                        <span className={`badge ${a.status === "SENT" ? "badge-pos" : a.status === "FAILED" ? "badge-neg" : "badge-amber"}`}>
                          {a.status}
                        </span>
                      </td>
                      <td>{a.attempts}</td>
                      <td title={a.last_error || a.body}>{a.subject}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Immutable Audit Log */}
        <div className="panel">
          <div className="panel-head">
            <span>SECURITY &amp; KILL-SWITCH AUDIT LOG ({audit.length})</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 220 }}>
            <table className="term-table">
              <thead>
                <tr>
                  <th>UTC</th>
                  <th>ACTOR</th>
                  <th>ACTION</th>
                  <th>TARGET</th>
                </tr>
              </thead>
              <tbody>
                {audit.length === 0 ? (
                  <tr><td colSpan={4} className="c muted">NO AUDIT ENTRIES</td></tr>
                ) : (
                  audit.map((r) => (
                    <tr key={r.id}>
                      <td className="muted">{r.ts_utc.slice(0, 19)}</td>
                      <td className="cyan">{r.actor}</td>
                      <td className="amber">{r.action}</td>
                      <td>{r.target}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
