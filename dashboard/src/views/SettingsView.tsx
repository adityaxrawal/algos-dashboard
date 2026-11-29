import { useEffect, useState } from "react";
import { Mail, RefreshCw, ShieldCheck } from "lucide-react";
import { api } from "../api/client";
import { useTerminalStore } from "../store/terminalStore";
import type {
  AuditLogRowDTO,
  OutboxAlertDTO,
  PreflightReportDTO,
  ReconcileResultDTO,
  SanitizedSettingsDTO,
  StrategySpecDTO,
} from "../types/terminal";
import { fmtINR, fmtNum } from "../utils/format";

export function SettingsView() {
  const { showToast, backtestNames } = useTerminalStore();
  const [settings, setSettings] = useState<SanitizedSettingsDTO | null>(null);
  const [alerts, setAlerts] = useState<OutboxAlertDTO[]>([]);
  const [audit, setAudit] = useState<AuditLogRowDTO[]>([]);
  const [specs, setSpecs] = useState<Record<string, StrategySpecDTO>>({});
  const [testRecipient, setTestRecipient] = useState("");
  const [reconcileRes, setReconcileRes] = useState<ReconcileResultDTO | null>(null);
  const [preflight, setPreflight] = useState<PreflightReportDTO | null>(null);
  const [requireStaticIp, setRequireStaticIp] = useState(true);

  // Reconciliation: source (journal|backtest) + arbitrary actual charge rows.
  const CHARGE_KEYS = [
    "brokerage",
    "stt",
    "transaction",
    "sebi",
    "ipft",
    "dp_charge",
    "gst",
    "stamp",
    "total",
  ] as const;
  const [reconSource, setReconSource] = useState<"journal" | "backtest">("journal");
  const [reconRunId, setReconRunId] = useState("");
  const [charges, setCharges] = useState<{ key: string; value: string }[]>([
    { key: "stt", value: "" },
    { key: "total", value: "" },
  ]);

  const loadAll = async () => {
    const [s, al, au, sp, pf] = await Promise.allSettled([
      api.settings(),
      api.alerts(undefined, 50),
      api.auditLog(50),
      api.strategySpecs(),
      api.opsPreflight(requireStaticIp),
    ]);
    if (s.status === "fulfilled") setSettings(s.value);
    if (al.status === "fulfilled") setAlerts(al.value);
    if (au.status === "fulfilled") setAudit(au.value);
    if (sp.status === "fulfilled") setSpecs(sp.value);
    if (pf.status === "fulfilled") setPreflight(pf.value);
  };

  useEffect(() => {
    loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requireStaticIp]);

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
      for (const c of charges) {
        const v = Number(c.value);
        if (c.key.trim() && Number.isFinite(v)) actual[c.key.trim()] = v;
      }
      const res = await api.reconcileContractNote(
        reconSource,
        actual,
        reconSource === "backtest" && reconRunId ? reconRunId : undefined,
      );
      setReconcileRes(res);
      showToast(`Reconciled ${reconSource} charges (diff ${fmtINR(res.total_diff_inr)})`, "info");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  return (
    <div className="view-settings">
      <div className="grid-2">
        {/* Security, Credentials Status & Gmail SMTP Test */}
        <div className="panel panel--form">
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
                className="input"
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
              <div className="mono preflight-block" style={{ fontSize: "var(--fs-chrome)", display: "flex", flexDirection: "column", gap: 6 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span>
                    Live Preflight:{" "}
                    <span className={preflight.passed ? "pos" : "neg"}>
                      {preflight.passed ? "READY" : "BLOCKED"}
                    </span>
                  </span>
                  <span className="muted">· Token: {preflight.token_validity ?? "—"}</span>
                  <span className="muted">
                    · IP: {preflight.public_ip ?? "—"}
                    {preflight.registered_ips?.length ? ` (registered: ${preflight.registered_ips.join(", ")})` : ""}
                  </span>
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", display: "flex", alignItems: "center", gap: 4, cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={requireStaticIp}
                      onChange={(e) => setRequireStaticIp(e.target.checked)}
                    />
                    REQUIRE STATIC IP
                  </label>
                </div>

                {/* Every blocker/warning string is rendered verbatim from the API response. */}
                {preflight.blockers?.length > 0 && (
                  <div>
                    <div className="neg" style={{ fontSize: "var(--fs-micro)", marginBottom: 2 }}>BLOCKERS ({preflight.blockers.length})</div>
                    {preflight.blockers.map((b, i) => (
                      <div key={i} className="neg">· {b}</div>
                    ))}
                  </div>
                )}
                {preflight.warnings?.length > 0 && (
                  <div>
                    <div className="amber" style={{ fontSize: "var(--fs-micro)", marginBottom: 2 }}>WARNINGS ({preflight.warnings.length})</div>
                    {preflight.warnings.map((w, i) => (
                      <div key={i} className="amber">· {w}</div>
                    ))}
                  </div>
                )}
                {Object.keys(preflight.checks || {}).length > 0 && (
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    {Object.entries(preflight.checks).map(([k, ok]) => (
                      <span key={k} className={`badge ${ok ? "badge-pos" : "badge-neg"}`} title={k}>
                        {k.replace(/_/g, " ")}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Contract-Note Cost Reconciliation */}
        <div className="panel panel--form">
          <div className="panel-head">
            <span>CONTRACT-NOTE RECONCILIATION</span>
            <button className="btn btn-xs btn-amber" onClick={handleReconcile}>
              <ShieldCheck size={10} /> RECONCILE
            </button>
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {/* Source: journal CSV or a backtest run's trades CSV (POST /api/reports/reconcile) */}
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
              <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                SOURCE
                <select
                  className="select"
                  value={reconSource}
                  onChange={(e) => setReconSource(e.target.value as "journal" | "backtest")}
                  style={{ display: "block" }}
                >
                  <option value="journal">journal (fills.csv)</option>
                  <option value="backtest">backtest run</option>
                </select>
              </label>
              {reconSource === "backtest" && (
                <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                  RUN
                  <select
                    className="select"
                    value={reconRunId}
                    onChange={(e) => setReconRunId(e.target.value)}
                    style={{ display: "block" }}
                  >
                    <option value="">SELECT RUN…</option>
                    {backtestNames.map((n) => (
                      <option key={n} value={n}>{n}</option>
                    ))}
                  </select>
                </label>
              )}
            </div>

            {/* Arbitrary actual charge rows → `actual_charges` map */}
            <div>
              <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginBottom: 3 }}>ACTUAL CHARGES (INR)</div>
              <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                {charges.map((c, i) => (
                  <div key={i} style={{ display: "flex", gap: 4 }}>
                    <select
                      className="select"
                      value={c.key}
                      onChange={(e) => {
                        const next = [...charges];
                        next[i] = { ...next[i], key: e.target.value };
                        setCharges(next);
                      }}
                      style={{ width: 150 }}
                    >
                      {[...new Set([c.key, ...CHARGE_KEYS])].map((k) => (
                        <option key={k} value={k}>{k}</option>
                      ))}
                    </select>
                    <input
                      className="input"
                      type="number"
                      placeholder="0"
                      value={c.value}
                      onChange={(e) => {
                        const next = [...charges];
                        next[i] = { ...next[i], value: e.target.value };
                        setCharges(next);
                      }}
                      style={{ flex: 1 }}
                    />
                    <button
                      className="btn btn-xs"
                      onClick={() => setCharges(charges.filter((_, j) => j !== i))}
                      title="Remove row"
                    >
                      ✕
                    </button>
                  </div>
                ))}
                <button
                  className="btn btn-xs"
                  onClick={() => setCharges([...charges, { key: "brokerage", value: "" }])}
                >
                  + ADD CHARGE
                </button>
              </div>
            </div>

            {reconcileRes && (
              <div className="mono" style={{ fontSize: "var(--fs-chrome)", display: "flex", flexDirection: "column", gap: 4 }}>
                <div>
                  Modelled: <b>{fmtINR(reconcileRes.modelled_total_inr)}</b> · Actual:{" "}
                  <b>{fmtINR(reconcileRes.actual_total_inr)}</b> · Diff:{" "}
                  <span className={Math.abs(reconcileRes.total_diff_inr) > 5 ? "neg" : "pos"}>
                    {fmtINR(reconcileRes.total_diff_inr)}
                  </span>
                </div>
                {reconcileRes.line_items?.length > 0 && (
                  <table className="term-table">
                    <thead>
                      <tr>
                        <th>ITEM</th>
                        <th className="r">MODELLED</th>
                        <th className="r">ACTUAL</th>
                        <th className="r">DIFF</th>
                        <th className="r">DIFF %</th>
                      </tr>
                    </thead>
                    <tbody>
                      {reconcileRes.line_items.map((li, i) => (
                        <tr key={i}>
                          <td className="amber">{li.item}</td>
                          <td className="r">{fmtINR(li.modelled_inr)}</td>
                          <td className="r">{fmtINR(li.actual_inr)}</td>
                          <td className={`r ${li.diff_inr >= 0 ? "pos" : "neg"}`}>{fmtINR(li.diff_inr)}</td>
                          <td className="r">{fmtNum(li.diff_pct)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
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
        <div className="table-wrap">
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
                  <td className="muted wrap-cell">{sp.hypothesis}</td>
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
          <div className="table-wrap">
            <table className="term-table">
              <thead>
                <tr>
                  <th>CREATED</th>
                  <th>SEV</th>
                  <th>STATUS</th>
                  <th className="r">ATTEMPTS</th>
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
                      <td className="r">{a.attempts}</td>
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
          <div className="table-wrap">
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
