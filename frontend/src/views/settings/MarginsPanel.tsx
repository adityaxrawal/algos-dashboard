import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

/** M26: Dhan's public margin sheet (equity leverage + ASM/GSM/ESM/SMS lists) and the cap on intraday leverage. */
export function MarginsPanel() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  const [f, setF] = useState({ sheet: "", cap: "" });
  useEffect(() => {
    const m = q.data?.defaults.margins;
    if (m) setF({ sheet: m.sheet_id, cap: String(m.equity_intraday_leverage_cap) });
  }, [q.data]);
  const cap = Number(f.cap);
  const valid = f.sheet.trim() !== "" && Number.isFinite(cap) && cap >= 1 && cap <= 5;
  const save = useMutation({
    mutationFn: () => v1.putSettings({ margins: { sheet_id: f.sheet.trim(), equity_intraday_leverage_cap: cap } }),
    onSuccess: (s) => { qc.setQueryData(["v1", "settings"], s); showToast("Margin settings saved", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return (
    <div className="panel" data-testid="equity-margins">
      <div className="panel-head"><span>EQUITY MARGINS</span></div>
      <div className="panel-body">
        <div className="mono muted u-fs-micro u-mb-6px">
          Intraday (MIS) entries reserve 1 / min(Dhan's leverage, this cap) of their value, in backtests and deployments; delivery (CNC) is full cash.
          The sheet is imported with <span className="mono">algod margins-import</span> (and nightly); it has no history, so backtests apply the latest snapshot to the whole period.
        </div>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        <fieldset disabled={!q.data} className="u-b-0 u-p-0 u-m-0">
          <div className="config-form-grid">
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("INTRADAY LEVERAGE CAP (1-5x)")}<input className="input" data-testid="lev-cap" inputMode="decimal" value={f.cap} onChange={(e) => setF({ ...f, cap: e.target.value })} /></label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("DHAN MARGIN SHEET ID (Google Sheets)")}<input className="input mono" data-testid="lev-sheet" value={f.sheet} onChange={(e) => setF({ ...f, sheet: e.target.value })} /></label>
          </div>
        </fieldset>
        <div className="u-mt-8px"><button className="btn btn-amber" data-testid="lev-save" disabled={save.isPending || !q.data || !valid} onClick={() => save.mutate()}>SAVE</button></div>
      </div>
    </div>
  );
}
