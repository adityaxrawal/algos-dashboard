import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type SyncStatus } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, HCell, Panel } from "../../components/ui";
import { DATA_SYNC_KEY, useDataSync } from "../../hooks/useDataSync";
import { useTerminalStore } from "../../store/terminalStore";
import { syncChip } from "../../utils/dataSync";
import { fmtIstTime } from "../../utils/istTime";
import { SyncSettings } from "./SyncSettings";

const ist = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("en-GB", { timeZone: "Asia/Kolkata", hour12: false }).replace(",", "") : "—";

function Controls({ s }: { s: SyncStatus }) {
  const qc = useQueryClient();
  const showToast = useTerminalStore((st) => st.showToast);
  const done = () => void qc.invalidateQueries({ queryKey: DATA_SYNC_KEY });
  const onErr = (e: unknown) => showToast(formatError(e), "err");
  const pause = useMutation({ mutationFn: s.paused ? v1.dataSyncResume : v1.dataSyncPause, onSuccess: done, onError: onErr });
  const run = useMutation({
    mutationFn: v1.dataSyncRun,
    onSuccess: (r) => { showToast(r.mode === "planned" ? "Catch-up planned" : "One-shot sync started", "ok"); done(); },
    onError: onErr,
  });
  return (
    <div className="row">
      <button className="btn btn-xs" disabled={run.isPending || s.paused} onClick={() => run.mutate()}>RUN NOW</button>
      <button className="btn btn-xs" disabled={pause.isPending} onClick={() => pause.mutate()} aria-pressed={s.paused}>
        {s.paused ? "RESUME" : "PAUSE"}
      </button>
    </div>
  );
}

function Timeframes({ s }: { s: SyncStatus }) {
  if (!s.timeframes.length) return <div className="mono muted">NO SERIES IN THE CATALOG YET.</div>;
  return (
    <table className="term-table" aria-label="Sync progress per timeframe">
      <thead><tr><th>TF</th><th>SERIES</th><th>LAST OFFICIAL BAR</th><th>DONE TODAY</th><th>OPEN</th><th>FAILED</th></tr></thead>
      <tbody>
        {s.timeframes.map((t) => (
          <tr key={t.tf}>
            <td className="mono">{t.tf}</td><td className="mono">{t.series}</td><td className="mono">{ist(t.last_official)}</td>
            <td className="mono">{t.done_today}</td><td className="mono">{t.open}</td>
            <td className={`mono${t.failed ? " neg" : ""}`}>{t.failed}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function FailedTasks() {
  const qc = useQueryClient();
  const showToast = useTerminalStore((st) => st.showToast);
  const q = useQuery({ queryKey: [...DATA_SYNC_KEY, "failed"], queryFn: () => v1.dataSyncTasks({ state: "failed", limit: 50 }) });
  const retry = useMutation({
    mutationFn: v1.dataSyncRetry,
    onSuccess: () => void qc.invalidateQueries({ queryKey: DATA_SYNC_KEY }),
    onError: (e) => showToast(formatError(e), "err"),
  });
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  const items = q.data?.items ?? [];
  if (!items.length) return <div className="mono muted">NO FAILED TASKS.</div>;
  return (
    <table className="term-table" aria-label="Failed sync tasks">
      <thead><tr><th>SYMBOL</th><th>TF</th><th>KIND</th><th>WINDOW</th><th>TRIES</th><th>ERROR</th><th /></tr></thead>
      <tbody>
        {items.map((t) => (
          <tr key={t.id}>
            <td className="mono">{t.symbol}</td><td className="mono">{t.tf}</td><td className="mono">{t.kind}</td>
            <td className="mono">{t.window_start} → {t.window_end}</td><td className="mono">{t.attempts}</td>
            <td className="mono neg">{t.last_error ?? "—"}</td>
            <td><button className="btn btn-xs" disabled={retry.isPending} onClick={() => retry.mutate(t.id)} aria-label={`Retry ${t.symbol} ${t.tf}`}>RETRY</button></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function LiveAndProvisional({ s }: { s: SyncStatus }) {
  const l = s.live;
  return (
    <div className="stack-sm">
      <div className="mono fs-micro">
        LIVE {l.running ? `${l.connected ? "connected" : (l.feed ?? "down")} · ${l.seen ?? 0}/${l.instruments ?? 0} instruments · last bar ${l.last_bar ? fmtIstTime(l.last_bar) : "—"} · late ticks ${l.late_ticks ?? 0}` : s.live_capture ? "waiting for the session" : "off"}
      </div>
      {s.provisional_days.length > 0 && (
        <table className="term-table" aria-label="Provisional days">
          <thead><tr><th>PROVISIONAL DAY</th><th>SERIES</th><th>BARS</th><th>GAPS</th><th>OFFICIAL FAILED</th></tr></thead>
          <tbody>{s.provisional_days.map((d) => (
            <tr key={d.day}><td className="mono">{d.day}</td><td className="mono">{d.series}</td><td className="mono">{d.bars}</td>
              <td className="mono">{d.gaps}</td><td className={`mono${d.official_failed ? " amber" : ""}`}>{d.official_failed}</td></tr>
          ))}</tbody>
        </table>
      )}
      {s.agreement.length > 0 && (
        <table className="term-table" aria-label="Live versus official agreement">
          <thead><tr><th>DAY</th><th>SERIES</th><th>MINUTES IN BOTH</th><th>CLOSE WITHIN 1 TICK</th><th>VOLUME LIVE/OFFICIAL</th></tr></thead>
          <tbody>{s.agreement.map((a) => (
            <tr key={a.day}><td className="mono">{a.day}</td><td className="mono">{a.series}</td><td className="mono">{a.both_bars}</td>
              <td className="mono">{a.close_match_pct === null ? "—" : `${a.close_match_pct}%`}</td>
              <td className="mono">{a.volume_ratio === null ? "—" : a.volume_ratio.toFixed(3)}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}

/** F6 · DATA SYNC (M32.27): state, per-timeframe progress, failed tasks with retry, pause/resume, live capture. */
export function SyncPanel() {
  const q = useDataSync();
  const s = q.data;
  const chip = syncChip(s);
  return (
    <HCell span={12}>
      <Panel title="DATA SYNC" aria-label="Data sync" right={s ? <Controls s={s} /> : undefined}>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {!s && !q.isError && <div className="mono muted">Loading…</div>}
        {s && (
          <div className="stack-sm" data-testid="sync-panel">
            <div className="row">
              <Badge tone={chip.tone} title={chip.title}>{chip.text}</Badge>
              <span className="mono muted fs-micro">
                budget {s.budget.used}/{s.budget.allotment} · last EOD {s.last_eod_date ?? "—"} · universe {s.last_universe_refresh ?? "—"}
                {s.last_run ? ` · last run ${s.last_run.trigger} ${ist(s.last_run.started_at)} (${s.last_run.planned} planned)` : ""}
              </span>
            </div>
            <Timeframes s={s} />
            {s.rebases.length > 0 && (
              <div className="mono fs-micro amber">REBASES (price adjustment detected): {s.rebases.map((r) => `${r.symbol} ${r.tf} ${r.state}`).join(" · ")}</div>
            )}
            <FailedTasks />
            <LiveAndProvisional s={s} />
            <SyncSettings />
          </div>
        )}
      </Panel>
    </HCell>
  );
}
