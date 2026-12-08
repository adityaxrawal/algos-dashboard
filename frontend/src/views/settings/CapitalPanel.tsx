import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;
const AMOUNTS = [["live", "LIVE CAPITAL (₹)"], ["equity", "EQUITY SLEEVE (₹)"], ["fno", "F&O SLEEVE (₹)"]] as const;
const STOPS = [["account_stop_pct", "ACCOUNT STOP (%)"], ["equity_stop_pct", "EQUITY SLEEVE STOP (%)"], ["fno_stop_pct", "F&O SLEEVE STOP (%)"]] as const;
type Form = Record<(typeof AMOUNTS)[number][0] | (typeof STOPS)[number][0], string>;

/** M27.6: live capital, its sleeves and their drawdown stops. A §6.2 gate run trades its sleeve's amount and must keep
 * its max drawdown within ⅔ of the sleeve stop. Amounts are decimal rupee strings (never floats). */
export function CapitalPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  const [f, setF] = useState<Form | null>(null);
  useEffect(() => {
    const c = q.data?.defaults.capital;
    if (c) setF({ live: c.live, equity: c.equity, fno: c.fno, account_stop_pct: String(c.account_stop_pct),
                  equity_stop_pct: String(c.equity_stop_pct), fno_stop_pct: String(c.fno_stop_pct) });
  }, [q.data]);
  const amountOk = (v: string) => /^\d+(\.\d{1,2})?$/.test(v.trim()) && Number(v) > 0;
  const pctOk = (v: string) => Number.isFinite(Number(v)) && Number(v) > 0 && Number(v) <= 100;
  const sumOk = f !== null && Number(f.equity) + Number(f.fno) <= Number(f.live);
  const valid = f !== null && AMOUNTS.every(([k]) => amountOk(f[k])) && STOPS.every(([k]) => pctOk(f[k])) && sumOk;
  const cash = f !== null && valid ? Number(f.live) - Number(f.equity) - Number(f.fno) : null;
  const save = useMutation({
    mutationFn: () => v1.putSettings({ capital: {
      live: f!.live.trim(), equity: f!.equity.trim(), fno: f!.fno.trim(),
      account_stop_pct: Number(f!.account_stop_pct), equity_stop_pct: Number(f!.equity_stop_pct), fno_stop_pct: Number(f!.fno_stop_pct),
    } }),
    onSuccess: (s) => { qc.setQueryData(["v1", "settings"], s); showToast("Capital settings saved", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return (
    <div className="panel" data-testid="capital-sleeves">
      <div className="panel-head"><span>CAPITAL &amp; SLEEVES</span></div>
      <div className="panel-body">
        <div className="mono muted u-fs-micro u-mb-6px">
          Strategy-gate runs trade their sleeve's amount; a strategy passes only if its max drawdown stays within ⅔ of the sleeve stop.
          {cash !== null && <> Cash buffer: ₹{cash.toLocaleString("en-IN")}.</>}
          {f !== null && !sumOk && <span className="neg"> The sleeves add up to more than live capital.</span>}
        </div>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        <fieldset disabled={!f} className="u-b-0 u-p-0 u-m-0">
          <div className="config-form-grid">
            {[...AMOUNTS, ...STOPS].map(([k, label]) => (
              <label key={k} className="u-d-flex u-fd-column u-gap-3px">{lbl(label)}
                <input className="input mono" data-testid={`cap-${k}`} inputMode="decimal" value={f?.[k] ?? ""}
                       onChange={(e) => f && setF({ ...f, [k]: e.target.value })} />
              </label>
            ))}
          </div>
        </fieldset>
        <div className="u-mt-8px"><button className="btn btn-amber" data-testid="cap-save" disabled={save.isPending || !valid} onClick={() => save.mutate()}>SAVE</button></div>
      </div>
    </div>
  );
}
