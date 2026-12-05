import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1, type DatasetHealth } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, HCell, HGrid, Panel } from "../../components/ui";
import { useDataHealth } from "../../hooks/useDataHealth";
import { COVERAGE_GLYPH, STATUS_WORD, hasDrilldown, lagText, statusTone, tokenLeft } from "../../utils/dataHealth";
import { fmtNum } from "../../utils/format";

const ist = (iso: string | null) => (iso ? new Date(iso).toLocaleString("en-GB", { timeZone: "Asia/Kolkata", hour12: false }).replace(",", "") : "—");

function Drilldown({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["v1", "data-health", id], queryFn: () => v1.dataHealthDetail(id, 60) });
  if (q.isError) return <ErrorCard err={q.error} onRetry={() => void q.refetch()} />;
  if (!q.data) return <div className="mono muted">Loading coverage…</div>;
  const d = q.data;
  return (
    <div className="stack-sm" data-testid={`drill-${id}`}>
      <div className="mono muted fs-micro">
        Last {d.coverage.length} days to {d.end} · stored {d.counts.ok ?? 0} · no session {d.counts.no_session ?? 0} · not published {d.counts.not_published ?? 0} ·
        errors {d.counts.error ?? 0} · duplicates {d.duplicates} · last fetch {ist(d.last_fetch)}
      </div>
      <div className="mono u-ws-wrap" aria-label="Coverage calendar, oldest first">
        {d.coverage.map((c) => {
          const g = COVERAGE_GLYPH[c.status];
          return <span key={c.date} className={g.tone === "muted" ? "muted" : g.tone === "pos" ? "pos" : g.tone === "amber" ? "amber" : "neg"} title={`${c.date}: ${g.word}`}>{g.ch}</span>;
        })}
      </div>
      <div className="mono muted fs-micro">● stored · ○ closed (NSE served another day) · ◌ not published · ✕ error · ▲ trading day never fetched · · weekend/holiday</div>
      {d.errors.length > 0 && (
        <table className="term-table"><tbody>{d.errors.slice(0, 8).map((e) => <tr key={e.trade_date}><td className="mono">{e.trade_date}</td><td className="mono neg">{e.error}</td></tr>)}</tbody></table>
      )}
      {d.violations.length > 0 && <div className="mono amber fs-micro">Quality flags: {d.violations.slice(0, 5).join(" · ")}</div>}
    </div>
  );
}

function Row({ d, open, onToggle }: { d: DatasetHealth; open: boolean; onToggle: () => void }) {
  const drill = hasDrilldown(d);
  return (
    <tr data-testid={`health-${d.id}`} data-status={d.status}>
      <td><Badge tone={statusTone(d.status)}>{STATUS_WORD[d.status]}</Badge></td>
      <td className="mono">{d.label}{!d.monitored && <span className="muted fs-micro"> · not in the nightly job</span>}</td>
      <td className="mono r">{d.last_date ?? "—"}</td>
      <td className="mono r">{d.expected_date ?? "—"}</td>
      <td className="mono">{lagText(d)}</td>
      <td className="mono muted">
        {d.symbols !== undefined ? `${fmtNum(d.symbols, 0)} symbols${d.behind ? ` · ${fmtNum(d.behind, 0)} behind` : ""}` : d.rows !== null ? `${fmtNum(d.rows, 0)} ${d.group === "NSE" && d.id !== "press_releases" ? "days" : "files"}` : ""}
        {d.errors > 0 && <span className="neg"> · {d.errors} error{d.errors === 1 ? "" : "s"}: {d.error_sample}</span>}
      </td>
      <td>{drill && <button className="btn btn-xs" onClick={onToggle} aria-expanded={open}>{open ? "HIDE" : "COVERAGE"}</button>}</td>
    </tr>
  );
}

function ReportViewer({ name }: { name: string }) {
  const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["v1", "data-report", name], queryFn: () => v1.dataReport(name), enabled: open });
  return (
    <>
      <button className="btn btn-xs" onClick={() => setOpen(!open)} data-testid="open-report">{open ? "HIDE REPORT" : `OPEN ${name}`}</button>
      {open && (
        <pre className="mono fs-micro u-maxh-260px u-ov-auto" data-testid="report-text">{q.isError ? "Could not load the report." : q.data ?? "Loading…"}</pre>
      )}
    </>
  );
}

/** F6 → DATA HEALTH (MIS-1, PAR-8, MIS-5): is yesterday's data in, without opening a terminal. */
export function HealthPanel() {
  const q = useDataHealth();
  const [drill, setDrill] = useState<string | null>(null);
  const h = q.data;
  const n = h?.nightly;
  return (
    <div className="stack" data-testid="data-health">
      <div className="hg-title mono">
        <span className="amber">DATA HEALTH</span>
        <span className="muted">is yesterday's data in? · refreshed every minute{h ? ` · as of ${ist(h.as_of)} IST` : ""}</span>
        {h && <Badge tone={h.summary.status === "green" ? "pos" : "amber"}>{h.summary.status === "green" ? "ALL CURRENT" : `${h.summary.red.length} STALE · ${h.summary.amber.length} BEHIND`}</Badge>}
      </div>
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {h && (
        <HGrid>
          <HCell span={12}>
            <Panel title="DATASETS" right={h.report ? <ReportViewer name={h.report.name} /> : <span className="mono muted fs-micro">no data-check report yet</span>}>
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
          <HCell span={8}>
            <Panel title="NIGHTLY JOB" right={<Badge tone={n!.state === "ok" ? "pos" : n!.state === "failed" ? "neg" : "muted"}>{n!.state.toUpperCase()}</Badge>}>
              <div className="stack-sm" data-testid="nightly-card">
                <div className="mono fs-chrome">
                  {n!.installed ? "LaunchAgent installed" : <span className="amber">LaunchAgent not installed — run <code>algod generate-launchd</code> then load <code>com.algod.nightly</code></span>}
                  {" · next run "}{ist(n!.next_run)} IST
                </div>
                <div className="mono muted fs-micro">last run {ist(n!.started_at)} → {ist(n!.ended_at)}{n!.exit_code !== null && ` · exit ${n!.exit_code}`}</div>
                {n!.steps.length > 0 && (
                  <table className="term-table"><tbody>{n!.steps.map((s) => (
                    <tr key={s.name}><td className="mono">{s.name}</td><td><Badge tone={s.rc === 0 ? "pos" : "neg"}>{s.rc === 0 ? "OK" : `FAILED (${s.rc})`}</Badge></td><td className="mono r muted">{fmtNum(s.seconds, 0)} s</td></tr>
                  ))}</tbody></table>
                )}
                {n!.log_tail.length > 0 && <pre className="mono fs-micro u-maxh-220px u-ov-auto" data-testid="nightly-log">{n!.log_tail.join("\n")}</pre>}
              </div>
            </Panel>
          </HCell>
          <HCell span={4}>
            <Panel title="DHAN TOKEN">
              <div className="stack-sm" data-testid="token-card">
                {!h.token.configured ? <div className="mono amber">No Dhan credentials configured.</div> : (
                  <>
                    <div className="mono">{h.token.valid ? <span className="pos">valid</span> : <span className="neg">not valid</span>} · {tokenLeft(h.token.hours_left)}</div>
                    <div className="mono muted fs-micro">expires {ist(h.token.expires_at ?? null)} IST</div>
                    {h.token.hours_left !== null && h.token.hours_left !== undefined && h.token.hours_left < 24 && <div className="mono amber fs-micro">The nightly Dhan fetch fails once the token expires — renew it in F9.</div>}
                  </>
                )}
              </div>
            </Panel>
          </HCell>
        </HGrid>
      )}
    </div>
  );
}
