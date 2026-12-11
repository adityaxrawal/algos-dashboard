import { createContext, useContext, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/errors";
import { v1, type CommandRun, type DatasetHealth } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, HCell, HGrid, Panel } from "../../components/ui";
import { useDataHealth } from "../../hooks/useDataHealth";
import { hasDrilldown, lagText, tokenLeft, universeLabel } from "../../utils/dataHealth";
import { COVERAGE_GLYPH, STATUS_WORD, statusTone } from "../../utils/dataHealthDisplay";
import { fixFor, showFix, type FixAction } from "../../utils/dataFix";
import { fmtNum } from "../../utils/format";
import { fmtIstDateTime as ist } from "../../utils/istTime";
import { useTerminalStore } from "../../store/terminalStore";

/** M33.7: what the HEALTH shortcuts do — open COMMANDS prefilled (FIX), or show a run that was just started. */
interface Shortcuts { onFix?: (fix: FixAction) => void; onStarted?: (run: CommandRun) => void }
const ShortcutsCtx = createContext<Shortcuts>({});

const GLYPH_CLS: Record<string, string> = { muted: "muted", pos: "pos", amber: "amber" };

type DrilldownData = Awaited<ReturnType<typeof v1.dataHealthDetail>>;

function DrilldownSummary({ d }: { d: DrilldownData }) {
  const { ok = 0, no_session = 0, not_published = 0, error = 0 } = d.counts;
  return (
    <div className="mono muted fs-micro">
      Last {d.coverage.length} days to {d.end} · stored {ok} · no session {no_session} · not published {not_published} ·
      errors {error} · duplicates {d.duplicates} · last fetch {ist(d.last_fetch)}
    </div>
  );
}

function DrilldownExtras({ errors, violations }: { errors: DrilldownData["errors"]; violations: string[] }) {
  return (
    <>
      {errors.length > 0 && (
        <table className="term-table"><tbody>{errors.slice(0, 8).map((e) => <tr key={e.trade_date}><td className="mono">{e.trade_date}</td><td className="mono neg">{e.error}</td></tr>)}</tbody></table>
      )}
      {violations.length > 0 && <div className="mono amber fs-micro">Quality flags: {violations.slice(0, 5).join(" · ")}</div>}
    </>
  );
}

function Drilldown({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["v1", "data-health", id], queryFn: () => v1.dataHealthDetail(id, 60) });
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data) return <div className="mono muted">Loading coverage…</div>;
  const d = q.data;
  return (
    <div className="stack-sm" data-testid={`drill-${id}`}>
      <DrilldownSummary d={d} />
      <div className="mono u-ws-wrap" aria-label="Coverage calendar, oldest first">
        {d.coverage.map((c) => {
          const g = COVERAGE_GLYPH[c.status];
          return <span key={c.date} className={GLYPH_CLS[g.tone] ?? "neg"} title={`${c.date}: ${g.word}`}>{g.ch}</span>;
        })}
      </div>
      <div className="mono muted fs-micro">● stored · ○ closed (NSE served another day) · ◌ not published · ✕ error · ▲ trading day never fetched · · weekend/holiday</div>
      <DrilldownExtras errors={d.errors} violations={d.violations} />
    </div>
  );
}

function storeUnit(d: DatasetHealth): string {
  return d.group === "NSE" && d.id !== "press_releases" ? "days" : "files";
}

function storeCountLabel(d: DatasetHealth): string {
  const universe = universeLabel(d);
  if (universe) return universe;
  if (d.id === "events") return `${fmtNum(d.rows ?? 0, 0)} events · event-aware strategies skip nothing after the last one`;
  if (d.id === "fno_margin_sample") return `${fmtNum(d.rows ?? 0, 0)} underlyings${d.in_session === false ? " · taken outside market hours" : ""} · none = Settings rates`;
  if (d.days_left !== undefined) return `${fmtNum(d.rows ?? 0, 0)} holidays in ${(d.last_date ?? "").slice(0, 4)} · after that every weekday counts as a session`;
  if (d.last_diff !== undefined) {
    const rows = d.rows === null ? "" : `${fmtNum(d.rows, 0)} scrips`;
    const diff = d.last_diff ? `last change: ${fmtNum(d.last_diff.leverage, 0)} leverage, ${fmtNum(d.last_diff.surveillance, 0)} list rows` : "no earlier snapshot";
    return [rows, diff].filter(Boolean).join(" · ");
  }
  if (d.symbols !== undefined) {
    const behind = d.behind ? ` · ${fmtNum(d.behind, 0)} behind` : "";
    return `${fmtNum(d.symbols, 0)} symbols${behind}`;
  }
  if (d.rows === null) return "";
  return `${fmtNum(d.rows, 0)} ${storeUnit(d)}`;
}

function RowStoreCell({ d }: { d: DatasetHealth }) {
  const errUnit = d.errors === 1 ? "error" : "errors";
  return (
    <td className="mono muted">
      {storeCountLabel(d)}
      {d.errors > 0 && <span className="neg"> · {d.errors} {errUnit}: {d.error_sample}</span>}
    </td>
  );
}

function rowDates(d: DatasetHealth) {
  return { lastDate: d.last_date ?? "—", expectedDate: d.expected_date ?? "—" };
}

function FixButton({ d }: { d: DatasetHealth }) {
  const { onFix } = useContext(ShortcutsCtx);
  const fix = fixFor(d);
  if (!onFix || !fix || !showFix(d)) return null;
  return (
    <button className="btn btn-xs btn-pos" onClick={() => onFix(fix)} title={`Open COMMANDS with ${fix.command} filled in`}
      data-testid={`fix-${d.id}`}>FIX</button>
  );
}

/** Start the nightly (or one of its steps) at once and show it in COMMANDS; refused by the server while one runs. */
function useRunNightly() {
  const { onStarted } = useContext(ShortcutsCtx);
  const qc = useQueryClient();
  const showToast = useTerminalStore((s) => s.showToast);
  return useMutation({
    mutationFn: (only?: string) => v1.runDataCommand("nightly", { fields: only ? { only } : {} }),
    onSuccess: (run) => {
      showToast(`Started ${run.preview[0] ?? "nightly"}`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "data-commands"] });
      onStarted?.(run);
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
}

function Row({ d, open, onToggle }: { d: DatasetHealth; open: boolean; onToggle: () => void }) {
  const drill = hasDrilldown(d);
  const toggleLabel = open ? "HIDE" : "COVERAGE";
  const { lastDate, expectedDate } = rowDates(d);
  return (
    <tr data-testid={`health-${d.id}`} data-status={d.status}>
      <td><Badge tone={statusTone(d.status)}>{STATUS_WORD[d.status]}</Badge></td>
      <td className="mono">{d.label}{!d.monitored && <span className="muted fs-micro"> · not in the nightly job</span>}</td>
      <td className="mono r">{lastDate}</td>
      <td className="mono r">{expectedDate}</td>
      <td className="mono">{lagText(d)}</td>
      <RowStoreCell d={d} />
      <td className="u-ws-nowrap">
        {drill && <button className="btn btn-xs" onClick={onToggle} aria-expanded={open}>{toggleLabel}</button>}
        <FixButton d={d} />
      </td>
    </tr>
  );
}

function reportBodyText(isError: boolean, data: string | undefined) {
  if (isError) return "Could not load the report.";
  return data ?? "Loading…";
}

function ReportViewer({ name }: { name: string }) {
  const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["v1", "data-report", name], queryFn: () => v1.dataReport(name), enabled: open });
  const label = open ? "HIDE REPORT" : `OPEN ${name}`;
  return (
    <>
      <button className="btn btn-xs" onClick={() => setOpen(!open)} data-testid="open-report">{label}</button>
      {open && <pre className="mono fs-micro u-maxh-260px u-ov-auto" data-testid="report-text">{reportBodyText(q.isError, q.data)}</pre>}
    </>
  );
}

type DataHealthData = NonNullable<ReturnType<typeof useDataHealth>["data"]>;

const NIGHTLY_TONE: Record<string, "pos" | "neg"> = { ok: "pos", failed: "neg", interrupted: "neg", missed: "neg" };

function NightlyStepsTable({ steps, running }: { steps: DataHealthData["nightly"]["steps"]; running: boolean }) {
  const run = useRunNightly();
  const { onStarted } = useContext(ShortcutsCtx);
  if (steps.length === 0) return null;
  return (
    <table className="term-table"><tbody>{steps.map((s) => (
      <tr key={s.name}>
        <td className="mono">{s.name}</td>
        <td><Badge tone={s.rc === 0 ? "pos" : "neg"}>{s.rc === 0 ? "OK" : `FAILED (${s.rc})`}</Badge></td>
        <td className="mono r muted">{fmtNum(s.seconds, 0)} s</td>
        <td>{onStarted && (
          <button className="btn btn-xs" disabled={running || run.isPending} onClick={() => run.mutate(s.name)}
            title={`algod nightly --only ${s.name}`} aria-label={`Rerun nightly step ${s.name}`}>RERUN</button>
        )}</td>
      </tr>
    ))}</tbody></table>
  );
}

function RunNightlyButton({ running }: { running: boolean }) {
  const run = useRunNightly();
  const { onStarted } = useContext(ShortcutsCtx);
  if (!onStarted) return null;
  return (
    <button className="btn btn-xs" disabled={running || run.isPending} onClick={() => run.mutate(undefined)}
      title={running ? "The nightly is running now" : "algod nightly (all steps, as at 22:00)"} data-testid="nightly-run-now">
      RUN NOW
    </button>
  );
}

function NightlyInstallLine({ installed, nextRun }: { installed: boolean; nextRun: string | null }) {
  return (
    <div className="mono fs-chrome">
      {installed ? "LaunchAgent installed" : <span className="amber">LaunchAgent not installed — run <code>algod generate-launchd</code> then load <code>com.algod.nightly</code></span>}
      {" · next run "}{ist(nextRun)} IST
    </div>
  );
}

function NightlyJobCard({ n }: { n: DataHealthData["nightly"] }) {
  const exitSuffix = n.exit_code !== null ? ` · exit ${n.exit_code}` : "";
  const running = n.state === "running";
  const right = (
    <span className="row u-gap-6px">
      <RunNightlyButton running={running} />
      <Badge tone={NIGHTLY_TONE[n.state] ?? "muted"}>{n.state.toUpperCase()}</Badge>
    </span>
  );
  return (
    <Panel title="NIGHTLY JOB" right={right}>
      <div className="stack-sm" data-testid="nightly-card">
        <NightlyInstallLine installed={n.installed} nextRun={n.next_run} />
        <div className="mono muted fs-micro">last run {ist(n.started_at)} → {ist(n.ended_at)}{exitSuffix}</div>
        <NightlyStepsTable steps={n.steps} running={running} />
        {n.log_tail.length > 0 && <pre className="mono fs-micro u-maxh-220px u-ov-auto" data-testid="nightly-log">{n.log_tail.join("\n")}</pre>}
      </div>
    </Panel>
  );
}

function TokenValidityLine({ valid, hoursLeft }: { valid: boolean | null | undefined; hoursLeft: number | null | undefined }) {
  return (
    <div className="mono">
      {valid ? <span className="pos">valid</span> : <span className="neg">not valid</span>} · {tokenLeft(hoursLeft)}
    </div>
  );
}

function TokenExpiryWarning({ hoursLeft }: { hoursLeft: number | null | undefined }) {
  if (typeof hoursLeft !== "number" || hoursLeft >= 24) return null;
  return <div className="mono amber fs-micro">The nightly Dhan fetch fails once the token expires — renew it in F9.</div>;
}

function TokenStatusBody({ token }: { token: DataHealthData["token"] }) {
  if (!token.configured) return <div className="mono amber">No Dhan credentials configured.</div>;
  return (
    <>
      <TokenValidityLine valid={token.valid} hoursLeft={token.hours_left} />
      <div className="mono muted fs-micro">expires {ist(token.expires_at ?? null)} IST</div>
      <TokenExpiryWarning hoursLeft={token.hours_left} />
    </>
  );
}

function DhanTokenCard({ token }: { token: DataHealthData["token"] }) {
  return (
    <Panel title="DHAN TOKEN">
      <div className="stack-sm" data-testid="token-card">
        <TokenStatusBody token={token} />
      </div>
    </Panel>
  );
}

function HealthSummaryBadge({ h }: { h: DataHealthData | undefined }) {
  if (!h) return null;
  const isGreen = h.summary.status === "green";
  const label = isGreen ? "ALL CURRENT" : `${h.summary.red.length} STALE · ${h.summary.amber.length} BEHIND`;
  return <Badge tone={isGreen ? "pos" : "amber"}>{label}</Badge>;
}

function HealthHeader({ h }: { h: DataHealthData | undefined }) {
  const asOfSuffix = h ? ` · as of ${ist(h.as_of)} IST` : "";
  return (
    <div className="hg-title mono">
      <span className="amber">DATA HEALTH</span>
      <span className="muted">is yesterday&apos;s data in? · refreshed every minute{asOfSuffix}</span>
      <HealthSummaryBadge h={h} />
    </div>
  );
}

function DatasetsHealthPanel({ h, drill, setDrill }: { h: DataHealthData; drill: string | null; setDrill: (id: string | null) => void }) {
  const right = h.report ? <ReportViewer name={h.report.name} /> : <span className="mono muted fs-micro">no data-check report yet</span>;
  return (
    <HCell span={12}>
      <Panel title="DATASETS" right={right}>
        <div className="table-wrap">
          <table className="term-table">
            <thead><tr><th>STATE</th><th>DATASET</th><th>LAST</th><th>EXPECTED</th><th>LAG</th><th>STORE</th><th /></tr></thead>
            <tbody>
              {h.datasets.map((d) => <Row key={d.id} d={d} open={drill === d.id} onToggle={() => setDrill(drill === d.id ? null : d.id)} />)}
            </tbody>
          </table>
        </div>
        {drill && <Drilldown id={drill} />}
      </Panel>
    </HCell>
  );
}

/** F6 → DATA HEALTH (MIS-1, PAR-8, MIS-5): is yesterday's data in, without opening a terminal. M33.7: FIX on a red or
 *  amber dataset opens COMMANDS with its refresh command filled in; the nightly card can run the nightly or one step. */
export function HealthPanel({ onFix, onStarted }: Shortcuts = {}) {
  const q = useDataHealth();
  const [drill, setDrill] = useState<string | null>(null);
  const h = q.data;
  return (
    <ShortcutsCtx.Provider value={{ onFix, onStarted }}>
    <div className="stack" data-testid="data-health">
      <HealthHeader h={h} />
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {h && (
        <HGrid>
          <DatasetsHealthPanel h={h} drill={drill} setDrill={setDrill} />
          <HCell span={8}><NightlyJobCard n={h.nightly} /></HCell>
          <HCell span={4}><DhanTokenCard token={h.token} /></HCell>
        </HGrid>
      )}
    </div>
    </ShortcutsCtx.Provider>
  );
}
