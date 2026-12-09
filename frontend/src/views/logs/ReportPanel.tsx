import { useState } from "react";
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type ReportBand, type ReportSleeve } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { DataTable } from "../../components/ui/DataTable";
import { useTerminalStore } from "../../store/terminalStore";
import { decSign } from "../../utils/decimal";
import { fmtDec } from "../../utils/decimalFormat";

const money = (x: string | number) => fmtDec(x, { dp: 2, sign: true });
const pnlTone = (x: string | number) => ((decSign(x) ?? 0) >= 0 ? "pos" : "neg");
const pct = (x: number | null | undefined) => (x == null ? "—" : `${(x * 100).toFixed(2)}%`);

/** M23.2: per-sleeve P&L; live sleeves show their drawdown against the M21 stop. */
function SleeveTable({ rows }: { rows: ReportSleeve[] }) {
  return (
    <DataTable
      items={rows}
      emptyText="No sleeves."
      headers={["SLEEVE", "MODE", "DEPS", "TRADES", "NET", "DD / STOP"]}
      renderRow={(s) => (
        <tr key={`${s.sleeve}-${s.mode}`}>
          <td className="mono">{s.label}</td><td className="mono">{s.mode}</td><td className="mono r">{s.deployments}</td>
          <td className="mono r">{s.n_trades}</td><td className={`mono r ${pnlTone(s.net_pnl)}`}>{money(s.net_pnl)}</td>
          <td className={`mono r ${s.tripped ? "neg" : ""}`}>{s.drawdown_pct == null ? "—" : `${s.drawdown_pct.toFixed(2)}% / ${s.stop_pct}%`}</td>
        </tr>
      )}
    />
  );
}

/** M23.2: each tested deployment against its edge-decay band (M23.1). */
function BandTable({ rows }: { rows: ReportBand[] }) {
  return (
    <DataTable
      items={rows}
      emptyText="No tested deployments with a band."
      headers={["STRATEGY", "MODE", "BAND", "SESSIONS", "CUM", "P5 … P95", "SIZE"]}
      renderRow={(b) => (
        <tr key={b.deployment_id}>
          <td className="mono">{b.strategy_id}</td><td className="mono">{b.mode}</td>
          <td className={`mono ${b.status === "below" ? "neg" : b.status === "above" ? "pos" : "muted"}`}>{(b.status ?? "?").toUpperCase()}</td>
          <td className="mono r">{b.sessions ?? "—"}</td><td className="mono r">{pct(b.cum_return)}</td>
          <td className="mono r">{b.p5 == null ? "—" : `${pct(b.p5)} … ${pct(b.p95)}`}</td>
          <td className={`mono r ${b.size_factor < 1 ? "amber" : ""}`}>×{b.size_factor}</td>
        </tr>
      )}
    />
  );
}

/** Daily / weekly report from stored trades and fills; the same numbers can be emailed as HTML (RPT-02). */
export function ReportPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const [period, setPeriod] = useState("daily");
  const [date, setDate] = useState("");
  const q = useQuery({ queryKey: ["v1", "report", period, date], queryFn: () => v1.report(period, date || undefined), placeholderData: keepPreviousData });
  const send = useMutation({
    mutationFn: () => v1.sendReport(period, date || undefined),
    onSuccess: (r) => showToast(r.queued ? `Queued: ${r.subject}` : "Already queued for this period", r.queued ? "ok" : "info"),
    onError: (e) => showToast(formatError(e), "err"),
  });
  const r = q.data;
  return (
    <div className="panel" data-testid="report-panel">
      <div className="panel-head">
        <span>REPORT</span>
        <span className="u-d-flex u-gap-6px">
          <select className="select" data-testid="report-period" value={period} onChange={(e) => setPeriod(e.target.value)}>
            <option value="daily">DAILY</option><option value="weekly">WEEKLY (7 DAYS)</option>
          </select>
          <input className="input" type="date" data-testid="report-date" value={date} onChange={(e) => setDate(e.target.value)} title="Blank = today (IST). Days are UTC dates." />
          <button className="btn btn-xs" data-testid="report-send" disabled={send.isPending} onClick={() => send.mutate()}>EMAIL</button>
        </span>
      </div>
      <div className="panel-body">
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {r && (
          <>
            <div className="mono u-mb-6px" data-testid="report-total">
              {r.window.from === r.window.to ? r.window.to : `${r.window.from} to ${r.window.to}`} · net <b className={pnlTone(r.totals.net_pnl)}>{money(r.totals.net_pnl)}</b> · {r.totals.n_trades} trades · costs {fmtDec(r.totals.costs, { dp: 2 })}
              {" · "}kill-switch events {r.kill_switch_events.length} · error lines {r.error_logs}
            </div>
            <DataTable
              items={r.deployments}
              emptyText="No deployments."
              headers={["STRATEGY", "MODE", "STATE", "TRADES", "NET", "COSTS", "WIN", "SLIP BPS"]}
              renderRow={(d) => (
                <tr key={d.deployment_id}>
                  <td className="mono">{d.strategy_id}</td><td className="mono">{d.mode}</td><td className="mono muted">{d.state}</td>
                  <td className="mono r">{d.n_trades}</td><td className={`mono r ${pnlTone(d.net_pnl)}`}>{money(d.net_pnl)}</td>
                  <td className="mono r">{fmtDec(d.costs, { dp: 2 })}</td>
                  <td className="mono r">{d.win_rate_pct == null ? "—" : `${d.win_rate_pct.toFixed(0)}%`}</td>
                  <td className="mono r">{d.avg_slippage_bps == null ? "—" : d.avg_slippage_bps.toFixed(1)}</td>
                </tr>
              )}
            />
            {r.sleeves && r.sleeves.length > 0 && (
              <div className="u-mt-6px" data-testid="report-sleeves">
                <div className="mono muted fs-micro">
                  SLEEVES{r.account ? ` · account DD ${r.account.drawdown_pct.toFixed(2)}% of ${r.account.stop_pct}% stop${r.account.tripped ? " — TRIPPED" : ""}` : ""}
                </div>
                <SleeveTable rows={r.sleeves} />
              </div>
            )}
            {r.bands && r.bands.length > 0 && (
              <div className="u-mt-6px" data-testid="report-bands">
                <div className="mono muted fs-micro">STRATEGY BANDS (EDGE DECAY)</div>
                <BandTable rows={r.bands} />
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
