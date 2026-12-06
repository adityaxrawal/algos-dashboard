import { useState } from "react";
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";
import { decSign, fmtDec } from "../../utils/decimal";

const money = (x: string | number) => fmtDec(x, { dp: 2, sign: true });
const pnlTone = (x: string | number) => ((decSign(x) ?? 0) >= 0 ? "pos" : "neg");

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
            {r.deployments.length === 0 ? <div className="mono muted">No deployments.</div> : (
              <table className="term-table">
                <thead><tr><th>STRATEGY</th><th>MODE</th><th>STATE</th><th>TRADES</th><th>NET</th><th>COSTS</th><th>WIN</th><th>SLIP BPS</th></tr></thead>
                <tbody>
                  {r.deployments.map((d) => (
                    <tr key={d.deployment_id}>
                      <td className="mono">{d.strategy_id}</td><td className="mono">{d.mode}</td><td className="mono muted">{d.state}</td>
                      <td className="mono r">{d.n_trades}</td><td className={`mono r ${pnlTone(d.net_pnl)}`}>{money(d.net_pnl)}</td>
                      <td className="mono r">{fmtDec(d.costs, { dp: 2 })}</td>
                      <td className="mono r">{d.win_rate_pct == null ? "—" : `${d.win_rate_pct.toFixed(0)}%`}</td>
                      <td className="mono r">{d.avg_slippage_bps == null ? "—" : d.avg_slippage_bps.toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </div>
    </div>
  );
}
