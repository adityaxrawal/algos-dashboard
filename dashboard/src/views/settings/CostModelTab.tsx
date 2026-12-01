import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1, type CostModelResp } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";

/** Indicative modelled cost of an intraday-equity ₹10L round trip from the *effective* rates. */
function preview(e: Record<string, number>): number {
  const turnover = 1_000_000;
  const brok = 2 * Math.min(e.brokerage_cap_intraday, e.brokerage_intraday_pct * turnover);
  const stt = e.stt_intraday_sell_pct * turnover;
  const txn = e.txn_nse_equity_pct * 2 * turnover;
  const sebi = e.sebi_turnover_pct * 2 * turnover;
  const ipft = e.ipft_pct * 2 * turnover;
  const stamp = e.stamp_intraday_buy_pct * turnover;
  return brok + stt + txn + sebi + ipft + stamp + e.gst_pct * (brok + txn + sebi + ipft);
}

function Segment({ name, fields, data }: { name: string; fields: string[]; data: CostModelResp }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Record<string, string>>({});
  useEffect(() => setDraft(Object.fromEntries(fields.map((f) => [f, String(data.effective[f])]))), [data, fields]);
  const done = (r: CostModelResp, msg: string) => { qc.setQueryData(["v1", "cost-model"], r); showToast(msg, "ok"); };
  const save = useMutation({
    mutationFn: () => v1.putCostSegment(name, Object.fromEntries(fields.map((f) => [f, Number(draft[f])]))),
    onSuccess: (r) => done(r, `${name} saved`),
    onError: (e) => showToast(formatError(e), "err"),
  });
  const reset = useMutation({
    mutationFn: () => v1.resetCostSegment(name),
    onSuccess: (r) => done(r, `${name} reset to defaults`),
    onError: (e) => showToast(formatError(e), "err"),
  });
  return (
    <div className="panel">
      <div className="panel-head"><span>{name.replace("_", " ").toUpperCase()}</span>
        <div style={{ display: "flex", gap: 6 }}>
          <button className="btn btn-xs btn-amber" disabled={save.isPending} onClick={() => save.mutate()}>SAVE</button>
          <button className="btn btn-xs" disabled={reset.isPending} onClick={() => { if (window.confirm(`Reset ${name} to the built-in defaults?`)) reset.mutate(); }}>RESET</button>
        </div>
      </div>
      <div className="panel-body">
        <table className="term-table">
          <thead><tr><th>CHARGE</th><th>DEFAULT</th><th>EFFECTIVE</th></tr></thead>
          <tbody>
            {fields.map((f) => (
              <tr key={f}>
                <td className="mono">{f}</td>
                <td className="mono muted r">{data.defaults[f]}</td>
                <td><input className="input" aria-label={f} inputMode="decimal" value={draft[f] ?? ""} onChange={(e) => setDraft({ ...draft, [f]: e.target.value })}
                  style={data.overrides[f] !== undefined ? { borderColor: "var(--amber)" } : undefined} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function CostModelTab() {
  const q = useQuery({ queryKey: ["v1", "cost-model"], queryFn: v1.costModel });
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {q.data && (
        <>
          <div className="mono" style={{ fontSize: "var(--fs-chrome)" }}>
            Indicative modelled cost of a ₹10L intraday-equity round trip: <b>₹{preview(q.data.effective).toFixed(2)}</b>.
            Amber borders mark your overrides. Rates are verified against Dhan's pricing page for equity only; F&amp;O exchange charges and 2026 F&amp;O STT are still unverified (see backtest/costs.py).
          </div>
          {Object.entries(q.data.segments).map(([name, fields]) => <Segment key={name} name={name} fields={fields} data={q.data} />)}
        </>
      )}
    </div>
  );
}
