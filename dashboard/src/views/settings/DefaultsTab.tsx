import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";

/** SET-01/02: platform defaults that pre-fill new backtests and deployments (timezone display is fixed to IST). */
export function DefaultsTab() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  const [capital, setCapital] = useState("");
  const [slip, setSlip] = useState("");
  const [sess, setSess] = useState({ entry_start: "", entry_end: "", square_off: "" });
  useEffect(() => {
    if (q.data) {
      setCapital(q.data.defaults.default_capital);
      setSlip(String(q.data.defaults.default_slippage_bps));
      setSess(q.data.defaults.session);
    }
  }, [q.data]);
  const save = useMutation({
    mutationFn: () => v1.putSettings({ default_capital: capital, default_slippage_bps: Number(slip), session: sess }),
    onSuccess: (s) => { qc.setQueryData(["v1", "settings"], s); showToast("Defaults saved", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;
  const col = { display: "flex", flexDirection: "column", gap: 3 } as const;
  const st = q.data?.settings as Record<string, unknown> | undefined;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="panel">
        <div className="panel-head"><span>PLATFORM DEFAULTS</span><span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>updated {q.data?.defaults.updated_at ?? "never"}</span></div>
        <div className="panel-body">
          {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
          <div className="config-form-grid">
            <label style={col}>{lbl("TIMEZONE DISPLAY")}<input className="input" value="IST" disabled /></label>
            <label style={col}>{lbl("DEFAULT CAPITAL ₹")}<input className="input" inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} /></label>
            <label style={col}>{lbl("DEFAULT SLIPPAGE (bps)")}<input className="input" inputMode="decimal" value={slip} onChange={(e) => setSlip(e.target.value)} /></label>
            {(["entry_start", "entry_end", "square_off"] as const).map((k) => (
              <label key={k} style={col}>{lbl(k.toUpperCase().replace("_", " ") + " (HH:MM)")}<input className="input" value={sess[k]} onChange={(e) => setSess({ ...sess, [k]: e.target.value })} /></label>
            ))}
          </div>
          <div style={{ marginTop: 8 }}><button className="btn btn-amber" disabled={save.isPending || !q.data} onClick={() => save.mutate()}>SAVE DEFAULTS</button></div>
        </div>
      </div>
      {st && (
        <div className="panel">
          <div className="panel-head"><span>ENVIRONMENT (SECRETS NEVER SHOWN)</span></div>
          <div className="panel-body mono" style={{ fontSize: "var(--fs-chrome)", lineHeight: 1.7 }}>
            Dhan credentials: {st.dhan_credentials_configured ? `configured (${String(st.dhan_client_id_masked)})` : "missing"} · live trading flag: {String(st.live_trading_enabled)} ·
            SMTP: {st.smtp_configured ? "configured" : "not configured"} · API token required: {String(st.api_token_required)}
          </div>
        </div>
      )}
    </div>
  );
}
