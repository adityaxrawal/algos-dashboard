import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { Badge, Gauge, HCell, HGrid, Kpi, KpiStrip, Panel, Stat } from "../../components/ui";
import { Empty } from "../../components/ui/States";
import { useTrippedBreakers } from "../../hooks/useBreakers";
import { depKeys } from "../../hooks/depKeys";
import { useNow } from "../../hooks/useNow";
import { useOrdersToday, useOrdersTodayCounts } from "../../hooks/useOrdersToday";
import { usePortfolio } from "../../hooks/usePortfolio";
import { useRiskHeadroom } from "../../hooks/useRiskHeadroom";
import { useTerminalStore } from "../../store/terminalStore";
import { sumDec } from "../../utils/decimal";
import { fmtDec } from "../../utils/decimalFormat";
import { fmtIstTime } from "../../utils/istTime";
import { attentionItems, buildDeploymentRows, flattenPositions, splitOrders } from "../../utils/monitor";
import { isActiveState } from "../../utils/portfolio";
import { istDate } from "../../utils/istTime";
import { marketSessions } from "../../utils/session";

/** Props that make a clickable table row reachable and activatable from the keyboard. */
const rowActivate = (fn: () => void) => ({
  tabIndex: 0,
  onClick: fn,
  onKeyDown: (e: React.KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fn();
    }
  },
});

const STATE_TONE: Record<string, "pos" | "amber" | "neg" | "muted"> = {
  running: "pos", paused: "amber", pausing: "amber", stopping: "amber", preflight: "amber", errored: "neg", failed: "neg",
};

function formatHeartbeat(ageS: number | null, stale: boolean): { text: string; tone: string } {
  if (ageS === null) return { text: "—", tone: "muted" };
  const suffix = stale ? " STALE" : "";
  return { text: `${Math.round(ageS)}s${suffix}`, tone: stale ? "amber" : "muted" };
}

function DeploymentMonitorRow({ r, onOpen }: { r: ReturnType<typeof buildDeploymentRows>[number]; onOpen: () => void }) {
  const hb = formatHeartbeat(r.heartbeatAgeS, r.stale);
  const modeTone = r.mode === "live" ? "neg" : "paper";
  const stateTone = STATE_TONE[r.state] ?? "muted";
  return (
    <tr className="clickable" {...rowActivate(onOpen)} title={`${r.id} — open on Fleet`}>
      <td className="mono">{r.strategy}</td>
      <td><Badge tone={modeTone}>{r.mode.toUpperCase()}</Badge></td>
      <td><Badge tone={stateTone}>{r.state.toUpperCase()}</Badge></td>
      <td className="r">{r.pnl === null ? <span className="muted">—</span> : <Stat value={r.pnl} signed dp={0} />}</td>
      <td className="r mono">{r.positions}</td>
      <td className="r"><Stat value={r.capital} dp={0} /></td>
      <td className={`r mono ${hb.tone}`}>{hb.text}</td>
    </tr>
  );
}

function DeploymentsPanel({ rows }: { rows: ReturnType<typeof buildDeploymentRows> }) {
  const focusDeployment = useTerminalStore((s) => s.focusDeployment);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const hasLive = rows.some((r) => r.mode === "live" && r.state !== "stopped" && r.state !== "created");
  return (
    <Panel
      title="DEPLOYMENTS"
      tone={hasLive ? "live" : "default"}
      flush
      right={<button className="btn btn-xs" onClick={() => setWorkspace("F1_FLEET")}>MANAGE</button>}
    >
      {rows.length === 0 ? (
        <Empty>No deployments yet — create one on Fleet (F1).</Empty>
      ) : (
        <div className="table-wrap">
          <table className="term-table">
            <thead>
              <tr><th>STRATEGY</th><th>MODE</th><th>STATE</th><th className="r">P&amp;L ₹</th><th className="r">POS</th><th className="r">CAPITAL ₹</th><th className="r">HEARTBEAT</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => <DeploymentMonitorRow key={r.id} r={r} onOpen={() => focusDeployment(r.id)} />)}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function PositionsPanel({ rows }: { rows: ReturnType<typeof flattenPositions> }) {
  const focusDeployment = useTerminalStore((s) => s.focusDeployment);
  return (
    <Panel title={`OPEN POSITIONS (${rows.length})`} flush>
      {rows.length === 0 ? (
        <Empty>No open positions.</Empty>
      ) : (
        <div className="table-wrap">
          <table className="term-table">
            <thead>
              <tr><th>SYMBOL</th><th>SIDE</th><th className="r">QTY</th><th className="r">AVG ₹</th><th className="r">EXPOSURE ₹</th><th>MODE</th><th>STRATEGY</th><th>PRODUCT</th></tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr key={`${p.deployment_id}:${p.symbol}`} className="clickable" {...rowActivate(() => focusDeployment(p.deployment_id))}>
                  <td className="mono">{p.symbol}</td>
                  <td className={`mono ${p.side === "LONG" ? "pos" : "neg"}`}>{p.side}</td>
                  <td className="r mono">{Math.abs(p.qty)}</td>
                  <td className="r"><Stat value={p.avg_price} dp={2} /></td>
                  <td className="r"><Stat value={p.exposure} dp={0} /></td>
                  <td><Badge tone={p.mode === "live" ? "neg" : "paper"}>{p.mode.toUpperCase()}</Badge></td>
                  <td className="mono muted">{p.strategy_id}</td>
                  <td className="mono muted">{p.product}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function OrdersPanels() {
  const q = useOrdersToday();
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const { working, fills } = splitOrders(q.rows, 8);
  const row = (o: (typeof q.rows)[number]) => (
    <tr key={o.order_id}>
      <td className="mono muted">{fmtIstTime(o.updated_at)}</td>
      <td className="mono">{o.symbol}</td>
      <td className={`mono ${o.side === "BUY" ? "pos" : "neg"}`}>{o.side}</td>
      <td className="r mono">{o.filled_qty}/{o.qty}</td>
      <td><Badge tone={o.mode === "live" ? "neg" : "paper"}>{(o.mode ?? "?").toUpperCase()}</Badge></td>
      <td className="mono muted">{o.state}</td>
    </tr>
  );
  const head = <thead><tr><th>TIME</th><th>SYMBOL</th><th>SIDE</th><th className="r">FILLED</th><th>MODE</th><th>STATE</th></tr></thead>;
  return (
    <HGrid>
      <HCell span={6}>
      <Panel title={`WORKING ORDERS (${working.length})`} flush right={<button className="btn btn-xs" onClick={() => setWorkspace("F5_BLOTTER")}>BLOTTER</button>}>
        {q.isError ? <div className="panel-body"><ErrorCard err={q.error} onRetry={() => void q.refetch()} /></div>
          : working.length === 0 ? <Empty>Nothing working.</Empty>
          : <div className="table-wrap"><table className="term-table">{head}<tbody>{working.map(row)}</tbody></table></div>}
      </Panel>
      </HCell>
      <HCell span={6}>
      <Panel title="RECENT FILLS" flush>
        {fills.length === 0 ? <Empty>No fills today.</Empty>
          : <div className="table-wrap"><table className="term-table">{head}<tbody>{fills.map(row)}</tbody></table></div>}
      </Panel>
      </HCell>
    </HGrid>
  );
}

function AttentionPanel({ items }: { items: ReturnType<typeof attentionItems> }) {
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  return (
    <Panel title={`NEEDS ATTENTION (${items.length})`} tone={items.some((i) => i.severity === "crit") ? "neg" : items.length ? "warn" : "default"}>
      {items.length === 0 ? (
        <div className="mono pos fs-chrome">All clear — no errors, stale heartbeats or mismatches.</div>
      ) : (
        <ul className="attention-list">
          {items.map((i, idx) => (
            <li key={idx} className={i.severity === "crit" ? "neg" : "amber"}>
              <span className="mono fs-chrome">{i.text}</span>
              <button className="btn btn-xs" onClick={() => setWorkspace(i.workspace)}>OPEN</button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

const SESSION_TONE: Record<string, "pos" | "cyan"> = { OPEN: "pos", "PRE-OPEN": "cyan" };

function fmtMinutesToChange(s: { next: string | null; minutesToChange: number | null }): string {
  if (s.minutesToChange === null || !s.next) return "";
  const h = Math.floor(s.minutesToChange / 60);
  return `${s.next} in ${h ? `${h}h ` : ""}${s.minutesToChange % 60}m`;
}

function SessionRow({ s }: { s: ReturnType<typeof marketSessions>[number] }) {
  return (
    <div className="row session-row">
      <span className="mono fs-chrome grow">{s.label}</span>
      <Badge tone={SESSION_TONE[s.state] ?? "muted"}>{s.state}</Badge>
      <span className="mono muted fs-micro session-next">{fmtMinutesToChange(s)}</span>
    </div>
  );
}

function formatCalendarReason(cal: NonNullable<Awaited<ReturnType<typeof v1.marketSession>>>): string {
  if (!cal.is_trading_day) return `Market closed — ${cal.reason}`;
  const prefix = cal.special ? `${cal.reason} ·` : "Regular session";
  return `${prefix} ${cal.open}–${cal.close}`;
}

function SessionCalendarNote({ cal, isError }: { cal: Awaited<ReturnType<typeof v1.marketSession>> | null; isError: boolean }) {
  if (!cal) {
    const fallback = isError ? "Calendar unavailable — weekday hours shown; holidays are not reflected." : "Loading calendar…";
    return <div className="mono amber fs-micro" data-testid="session-reason">{fallback}</div>;
  }
  return <div className="mono muted fs-micro" data-testid="session-reason">{formatCalendarReason(cal)}</div>;
}

function SessionsPanel() {
  const now = useNow(15_000);
  const today = istDate(now);
  const calQ = useQuery({ queryKey: ["v1", "market", "session", today], queryFn: () => v1.marketSession(today), staleTime: 60 * 60_000, retry: 1 });
  const sessions = marketSessions(now, calQ.data ?? null);
  return (
    <Panel title="MARKET HOURS (IST)">
      <div className="stack-sm">
        {sessions.map((s) => <SessionRow key={s.id} s={s} />)}
        <SessionCalendarNote cal={calQ.data ?? null} isError={calQ.isError} />
      </div>
    </Panel>
  );
}

function RiskEventsBody({
  isError,
  error,
  refetch,
  items,
}: {
  isError: boolean;
  error: unknown;
  refetch: () => void;
  items: { event_id: string; ts: string; type: string; reason: string }[];
}) {
  if (isError) return <ErrorCard err={error} onRetry={refetch} />;
  if (items.length === 0) return <div className="mono muted fs-chrome">None.</div>;
  return (
    <ul className="attention-list">
      {items.map((e) => (
        <li key={e.event_id}>
          <span className="mono fs-micro muted">{fmtIstTime(e.ts)}</span>
          <span className={`mono fs-chrome grow ${e.type === "risk_reject" ? "muted" : "neg"}`}>{e.type.replace("_", " ")} · {e.reason}</span>
        </li>
      ))}
    </ul>
  );
}

function RiskEventsPanel() {
  const q = useQuery({ queryKey: [...depKeys.risk, "events", "monitor"], queryFn: () => v1.riskEvents({ limit: 6 }), refetchInterval: 20_000 });
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const items = q.data?.items ?? [];
  return (
    <Panel title="RECENT RISK EVENTS" right={<button className="btn btn-xs" onClick={() => setWorkspace("F5_BLOTTER")}>ALL</button>}>
      <RiskEventsBody isError={q.isError} error={q.error} refetch={() => void q.refetch()} items={items} />
    </Panel>
  );
}

type PortfolioTotals = ReturnType<typeof usePortfolio>["portfolio"]["paper"];

function modePnlValue(totals: PortfolioTotals) {
  if (totals.deployments === 0) return "—";
  return totals.loaded ? <Stat value={totals.todayTotal} signed inr dp={0} /> : "…";
}

function modePnlSub(totals: PortfolioTotals, emptyLabel: string) {
  if (!totals.deployments) return emptyLabel;
  return `today R ${fmtDec(totals.todayRealized, { dp: 0, sign: true })} · U ${fmtDec(totals.unrealized, { dp: 0, sign: true })} · since start ${fmtDec(totals.total, { dp: 0, sign: true })}`;
}

function ModePnlKpi({ label, totals, emptyLabel }: { label: string; totals: PortfolioTotals; emptyLabel: string }) {
  const signOf = totals.deployments ? totals.todayTotal : undefined;
  return <Kpi label={label} value={modePnlValue(totals)} signOf={signOf} edge sub={modePnlSub(totals, emptyLabel)} />;
}

function MonitorKpiStrip({
  portfolio,
  depsCount,
  running,
  counts,
}: {
  portfolio: ReturnType<typeof usePortfolio>["portfolio"];
  depsCount: number;
  running: number;
  counts: ReturnType<typeof useOrdersTodayCounts>;
}) {
  const todayTotal = sumDec([portfolio.paper.todayTotal, portfolio.live.todayTotal]);
  const sinceStart = sumDec([portfolio.paper.total, portfolio.live.total]);
  const posUnit = portfolio.openPositions === 1 ? "" : "s";
  const ordersValue = counts.total === undefined ? "…" : String(counts.total);
  const rejectedSub = `${counts.rejected ?? "…"} rejected`;
  return (
    <KpiStrip>
      <ModePnlKpi label="PAPER P&L TODAY" totals={portfolio.paper} emptyLabel="no active paper" />
      <ModePnlKpi label="LIVE P&L TODAY" totals={portfolio.live} emptyLabel="no active live" />
      <Kpi label="COMBINED P&L TODAY" value={<Stat value={todayTotal} signed inr dp={0} />} signOf={todayTotal} sub={`since start ${fmtDec(sinceStart, { dp: 0, sign: true })}`} />
      <Kpi label="EXPOSURE (AT COST)" value={<Stat value={sumDec([portfolio.paper.exposure, portfolio.live.exposure])} inr dp={0} />} sub={`${portfolio.openPositions} open position${posUnit}`} />
      <Kpi label="RUNNING" value={`${running}/${depsCount}`} sub="deployments" />
      <Kpi label="ORDERS TODAY" value={ordersValue} sub={rejectedSub} />
    </KpiStrip>
  );
}

/** Monitor cockpit: the "am I OK right now?" screen. Everything here is read-only; actions deep-link to Fleet / Blotter / Broker. */
export function MonitorView() {
  const { portfolio, deps, pnlById, posById, deployments } = usePortfolio();
  const risk = useRiskHeadroom();
  const now = useNow(1000);
  const dhanStatus = useTerminalStore((s) => s.dhanStatus);
  const hasLive = deps.some((d) => d.mode === "live" && isActiveState(d.state));
  const reconQ = useQuery({ queryKey: ["v1", "reconciliation"], queryFn: v1.reconciliation, enabled: hasLive, refetchInterval: 15_000 });
  const counts = useOrdersTodayCounts();
  const trippedBreakers = useTrippedBreakers();

  const rows = buildDeploymentRows(deps, pnlById, posById, now);
  const positions = flattenPositions(deps, posById);
  const rc = reconQ.data;
  const attention = attentionItems({
    rows,
    killEngaged: risk.killEngaged,
    trippedBreakers,
    reconciliation: rc ? { status: rc.status, stale: rc.stale, diffs: rc.diffs.length } : null,
    hasCredentials: dhanStatus ? dhanStatus.has_credentials : true,
  });
  const running = deps.filter((d) => d.state === "running").length;

  return (
    <div className="monitor">
      <MonitorKpiStrip portfolio={portfolio} depsCount={deps.length} running={running} counts={counts} />

      {deployments.isError && <ErrorCard err={deployments.error} onRetry={() => void deployments.refetch()} />}

      <HGrid>
        <HCell span={8}><DeploymentsPanel rows={rows} /></HCell>
        {/* hoisted above every table on a phone (CSS order) */}
        <HCell span={4} className="hg-first-sm"><AttentionPanel items={attention} /></HCell>
        <HCell span={7}><PositionsPanel rows={positions} /></HCell>
        <HCell span={5}>
          <Panel title="RISK HEADROOM">
            <div className="stack-sm">
              {risk.gauges.map((g) => {
                const f = (v: string | null | undefined) => (g.unit === "inr" ? fmtDec(v, { inr: true, dp: 0 }) : fmtDec(v, { dp: 0 }));
                return <Gauge key={g.label} label={g.label} used={g.used} limit={g.limit} readout={`${f(g.used)} / ${f(g.limit)}`} />;
              })}
            </div>
          </Panel>
        </HCell>
        <HCell span={12}><OrdersPanels /></HCell>
        <HCell span={4}><SessionsPanel /></HCell>
        <HCell span={8}><RiskEventsPanel /></HCell>
      </HGrid>
    </div>
  );
}
