import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type DataSyncSettings } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { DATA_SYNC_KEY } from "../../hooks/useDataSync";
import { useTerminalStore } from "../../store/terminalStore";

const SETTINGS_KEY = ["v1", "data-sync-settings"] as const;
const TFS = ["daily", "5m", "1m"] as const;

/** Only the fields that differ from what is stored (a partial PUT). */
export function settingsDiff(stored: DataSyncSettings, draft: DataSyncSettings): Partial<DataSyncSettings> {
  const out: Record<string, unknown> = {};
  for (const k of Object.keys(draft) as (keyof DataSyncSettings)[]) {
    if (JSON.stringify(draft[k]) !== JSON.stringify(stored[k])) out[k] = draft[k];
  }
  return out as Partial<DataSyncSettings>;
}

function Switch({ label, on, busy, onToggle, hint }: { label: string; on: boolean; busy: boolean; onToggle: () => void; hint: string }) {
  return (
    <button className={`btn btn-xs${on ? " btn-pos" : ""}`} aria-pressed={on} disabled={busy} onClick={onToggle} title={hint}>
      {label} {on ? "ON" : "OFF"}
    </button>
  );
}

/** F6 · sync settings (settings key `data_sync`, SYN-08/09): the two switches save at once, the rest via SAVE. */
export function SyncSettings() {
  const qc = useQueryClient();
  const showToast = useTerminalStore((st) => st.showToast);
  const q = useQuery({ queryKey: SETTINGS_KEY, queryFn: v1.dataSyncSettings });
  const [draft, setDraft] = useState<DataSyncSettings | null>(null);
  useEffect(() => { if (q.data) setDraft(q.data.settings); }, [q.data]);
  const save = useMutation({
    mutationFn: v1.putDataSyncSettings,
    onSuccess: (r) => {
      qc.setQueryData(SETTINGS_KEY, r);
      void qc.invalidateQueries({ queryKey: DATA_SYNC_KEY });
      showToast("Sync settings saved — applied at the next tick", "ok");
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data || !draft) return <div className="mono muted">Loading settings…</div>;
  const stored = q.data.settings;
  const set = <K extends keyof DataSyncSettings>(k: K, v: DataSyncSettings[K]) => setDraft({ ...draft, [k]: v });
  const diff = settingsDiff(stored, draft);
  const dirty = Object.keys(diff).length > 0;
  return (
    <div className="stack-sm" data-testid="sync-settings">
      <div className="row">
        <Switch label="AUTO-SYNC" on={stored.enabled} busy={save.isPending} hint="Catch-up on start and the official EOD sync"
          onToggle={() => save.mutate({ enabled: !stored.enabled })} />
        <Switch label="LIVE CAPTURE" on={stored.live_capture} busy={save.isPending} hint="WebSocket 1-minute capture of the live universe and indices"
          onToggle={() => save.mutate({ live_capture: !stored.live_capture })} />
      </div>
      <div className="row u-gap-8px u-fw-wrap">
        <label className="mono fs-micro">EOD READY (IST)
          <input className="input u-w-110px" value={draft.eod_ready_time} onChange={(e) => set("eod_ready_time", e.target.value)} /></label>
        <label className="mono fs-micro">RATE req/s
          <input className="input u-w-110px" type="number" step="0.1" min={0.1} max={3} value={draft.background_rate}
            onChange={(e) => set("background_rate", Number(e.target.value))} /></label>
        <label className="mono fs-micro">DAILY ALLOTMENT
          <input className="input u-w-110px" type="number" min={0} value={draft.daily_allotment}
            onChange={(e) => set("daily_allotment", Math.trunc(Number(e.target.value)))} /></label>
        <label className="mono fs-micro">BACKFILLS / DAY
          <input className="input u-w-110px" type="number" min={0} value={draft.backfill_cap}
            onChange={(e) => set("backfill_cap", Math.trunc(Number(e.target.value)))} /></label>
        <label className="mono fs-micro">LIVE UNIVERSE
          <input className="input u-w-110px" value={draft.live_universe} onChange={(e) => set("live_universe", e.target.value)} /></label>
        <fieldset className="mono fs-micro u-d-flex u-gap-4px">
          <legend>TIMEFRAMES</legend>
          {TFS.map((tf) => (
            <label key={tf}><input type="checkbox" checked={draft.timeframes.includes(tf)}
              onChange={(e) => set("timeframes", e.target.checked ? TFS.filter((t) => t === tf || draft.timeframes.includes(t)) : draft.timeframes.filter((t) => t !== tf))} /> {tf}</label>
          ))}
        </fieldset>
      </div>
      <details>
        <summary className="mono fs-micro muted">PROBE-DEPENDENT (leave as is until the M32.0 probe says otherwise)</summary>
        <div className="row u-gap-8px">
          <label className="mono fs-micro"><input type="checkbox" checked={draft.intraday_gap_fill} onChange={(e) => set("intraday_gap_fill", e.target.checked)} /> intraday gap fill (V3)</label>
          <label className="mono fs-micro"><input type="checkbox" checked={draft.fno_same_day} onChange={(e) => set("fno_same_day", e.target.checked)} /> F&amp;O same day (V5)</label>
          <label className="mono fs-micro">LTT epoch (V2)
            <select className="select" value={draft.ltt_epoch} onChange={(e) => set("ltt_epoch", e.target.value as DataSyncSettings["ltt_epoch"])}>
              <option value="ist_as_utc">ist_as_utc</option><option value="utc">utc</option>
            </select></label>
        </div>
      </details>
      <div className="row">
        <button className="btn btn-xs" disabled={!dirty || save.isPending} onClick={() => save.mutate(diff)}>SAVE</button>
        <button className="btn btn-xs" disabled={!dirty} onClick={() => setDraft(stored)}>DISCARD</button>
      </div>
    </div>
  );
}
