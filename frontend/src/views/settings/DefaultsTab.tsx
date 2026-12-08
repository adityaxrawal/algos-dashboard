import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";
import { CapitalPanel } from "./CapitalPanel";
import { MarginsPanel } from "./MarginsPanel";

function EnvironmentPanel({ st }: { st: Record<string, unknown> }) {
  const dhanText = st.dhan_credentials_configured ? `configured (${String(st.dhan_client_id_masked)})` : "missing";
  return (
    <div className="panel">
      <div className="panel-head"><span>ENVIRONMENT (SECRETS NEVER SHOWN)</span></div>
      <div className="panel-body mono u-fs-chrome u-lh-1-7">
        Dhan credentials: {dhanText} · live trading flag: {String(st.live_trading_enabled)} ·
        SMTP: {st.smtp_configured ? "configured" : "not configured"} · API token required: {String(st.api_token_required)}
      </div>
    </div>
  );
}

function useDefaultsForm() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  const [capital, setCapital] = useState("");
  const [slip, setSlip] = useState("");
  const [sess, setSess] = useState({ entry_start: "", entry_end: "", square_off: "" });
  useEffect(() => {
    if (!q.data) return;
    setCapital(q.data.defaults.default_capital);
    setSlip(String(q.data.defaults.default_slippage_bps));
    setSess(q.data.defaults.session);
  }, [q.data]);
  const save = useMutation({
    mutationFn: () => v1.putSettings({ default_capital: capital, default_slippage_bps: Number(slip), session: sess }),
    onSuccess: (s) => { qc.setQueryData(["v1", "settings"], s); showToast("Defaults saved", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return { q, capital, setCapital, slip, setSlip, sess, setSess, save };
}

function DefaultsPanelBody({
  q,
  capital,
  setCapital,
  slip,
  setSlip,
  sess,
  setSess,
  savePending,
  onSave,
}: {
  q: { isError: boolean; error: unknown; data?: unknown; refetch: () => Promise<unknown> };
  capital: string;
  setCapital: (v: string) => void;
  slip: string;
  setSlip: (v: string) => void;
  sess: { entry_start: string; entry_end: string; square_off: string };
  setSess: (v: { entry_start: string; entry_end: string; square_off: string }) => void;
  savePending: boolean;
  onSave: () => void;
}) {
  const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;
  const saveDisabled = savePending || !q.data;
  return (
    <div className="panel-body">
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      <div className="config-form-grid">
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("TIMEZONE DISPLAY")}<input className="input" value="IST" disabled /></label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("DEFAULT CAPITAL ₹")}<input className="input" inputMode="decimal" value={capital} onChange={(e) => setCapital(e.target.value)} /></label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("DEFAULT SLIPPAGE (bps)")}<input className="input" inputMode="decimal" value={slip} onChange={(e) => setSlip(e.target.value)} /></label>
        {(["entry_start", "entry_end", "square_off"] as const).map((k) => (
          <label key={k} className="u-d-flex u-fd-column u-gap-3px">{lbl(k.toUpperCase().replace("_", " ") + " (HH:MM)")}<input className="input" value={sess[k]} onChange={(e) => setSess({ ...sess, [k]: e.target.value })} /></label>
        ))}
      </div>
      <div className="u-mt-8px"><button className="btn btn-amber" disabled={saveDisabled} onClick={onSave}>SAVE DEFAULTS</button></div>
    </div>
  );
}

/** SET-01/02: platform defaults that pre-fill new backtests and deployments (timezone display is fixed to IST). */
export function DefaultsTab() {
  const { q, capital, setCapital, slip, setSlip, sess, setSess, save } = useDefaultsForm();
  const st = q.data?.settings as Record<string, unknown> | undefined;
  const updatedAt = q.data ? q.data.defaults.updated_at : "never";
  return (
    <div className="stack">
      <div className="panel">
        <div className="panel-head"><span>PLATFORM DEFAULTS</span><span className="muted mono fs-micro">updated {updatedAt}</span></div>
        <DefaultsPanelBody
          q={q} capital={capital} setCapital={setCapital} slip={slip} setSlip={setSlip}
          sess={sess} setSess={setSess} savePending={save.isPending} onSave={() => save.mutate()}
        />
      </div>
      <CapitalPanel />
      <MarginsPanel />
      {st && <EnvironmentPanel st={st} />}
    </div>
  );
}
