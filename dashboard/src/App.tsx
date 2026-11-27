import { useCallback, useEffect, useState } from "react";
import {
  api,
  ComparisonRow,
  EquityPoint,
  FillRecord,
  fmt,
  HeartbeatRecord,
  JournalState,
  LivePosition,
  OrderRecord,
  PositionsState,
  Status,
  StrategyScenario,
  Summary,
  Trade,
  ValidationReport,
} from "./api";

/* ---------- chart: timestamp-scaled equity + drawdown + hover ---------- */

function EquityChart({
  points,
  seedPeakZero = false,
}: {
  points: EquityPoint[];
  seedPeakZero?: boolean;
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  if (points.length === 0) return <p className="muted">No equity data.</p>;

  const values = points.map((p) => p.equity);
  const rawMin = seedPeakZero ? Math.min(0, ...values) : Math.min(...values);
  const rawMax = seedPeakZero ? Math.max(0, ...values) : Math.max(...values);
  const span = rawMax - rawMin || 1;
  const baseline = seedPeakZero ? 0 : points[0].equity;

  let peak = seedPeakZero ? 0 : -Infinity;
  const dd = values.map((v) => {
    peak = Math.max(peak, v);
    return Math.max(0, peak - v);
  });
  const maxDdInr = Math.max(0, ...dd);
  const ddScale = Math.max(maxDdInr, 1);

  const W = 800;
  const H = 220;
  const DH = 70;
  const PAD = 6;
  const t0 = new Date(points[0].timestamp).getTime();
  const t1 = new Date(points[points.length - 1].timestamp).getTime();
  const tSpan = t1 - t0 || 1;

  const xOf = (idx: number) =>
    points.length === 1
      ? W / 2
      : ((new Date(points[idx].timestamp).getTime() - t0) / tSpan) * W;
  const yOf = (v: number) => PAD + (1 - (v - rawMin) / span) * (H - 2 * PAD);

  const ddPath =
    points.length === 1
      ? `M0,${((dd[0] / ddScale) * DH).toFixed(1)} L${W},${((dd[0] / ddScale) * DH).toFixed(1)} L${W},${DH} L0,${DH} Z`
      : points
          .map((_p, i) => `${i ? "L" : "M"}${xOf(i).toFixed(1)},${((dd[i] / ddScale) * DH).toFixed(1)}`)
          .join(" ") + ` L${W},${DH} L0,${DH} Z`;

  const hiIdx = hoverIdx !== null && hoverIdx < points.length ? hoverIdx : null;

  return (
    <div className="chart-wrap">
      <div className="y-labels muted">
        <span>₹{fmt(rawMax, 0)}</span>
        <span>₹{fmt((rawMax + rawMin) / 2, 0)}</span>
        <span>₹{fmt(rawMin, 0)}</span>
      </div>
      <div className="chart-body">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="curve"
          preserveAspectRatio="none"
          onMouseMove={(e) => {
            if (points.length === 1) {
              setHoverIdx(0);
              return;
            }
            const rect = e.currentTarget.getBoundingClientRect();
            const frac = Math.min(1, Math.max(0, (e.clientX - rect.left) / (rect.width || 1)));
            setHoverIdx(Math.min(points.length - 1, Math.round(frac * (points.length - 1))));
          }}
          onMouseLeave={() => setHoverIdx(null)}
        >
          <line
            x1="0"
            y1={yOf(baseline).toFixed(1)}
            x2={W}
            y2={yOf(baseline).toFixed(1)}
            stroke="rgba(139,149,163,0.3)"
            strokeDasharray="4 4"
            strokeWidth="1"
          />
          {points.length > 1 ? (
            <polyline
              points={points.map((p, i) => `${xOf(i).toFixed(1)},${yOf(p.equity).toFixed(1)}`).join(" ")}
              fill="none"
              stroke="var(--accent)"
              strokeWidth="2"
            />
          ) : (
            <circle cx={xOf(0)} cy={yOf(points[0].equity)} r="5" fill="var(--accent)" />
          )}
          {hiIdx !== null && (
            <>
              <line
                x1={xOf(hiIdx).toFixed(1)}
                y1="0"
                x2={xOf(hiIdx).toFixed(1)}
                y2={H}
                stroke="rgba(255,255,255,0.25)"
                strokeWidth="1"
              />
              <circle
                cx={xOf(hiIdx).toFixed(1)}
                cy={yOf(points[hiIdx].equity).toFixed(1)}
                r="4"
                fill="var(--text)"
              />
            </>
          )}
        </svg>
        <svg viewBox={`0 0 ${W} ${DH}`} className="curve-dd" preserveAspectRatio="none">
          <path d={ddPath} fill="rgba(240,97,109,0.25)" stroke="var(--neg)" strokeWidth="1" />
        </svg>
        <div className="axis-row muted">
          <span>{points[0].timestamp.slice(0, 10)}</span>
          <span>
            {hiIdx !== null
              ? `${points[hiIdx].timestamp.slice(0, 16)} · ₹${fmt(points[hiIdx].equity, 0)} (DD ₹${fmt(dd[hiIdx], 0)})`
              : `drawdown (₹${fmt(maxDdInr, 0)} max)`}
          </span>
          <span>{points[points.length - 1].timestamp.slice(0, 10)}</span>
        </div>
      </div>
    </div>
  );
}

/* ---------- metrics grid from the backend summary ---------- */

function MetricsGrid({ s }: { s: Summary | null }) {
  if (!s) return <p className="muted">No summary metrics (run `algod backtest` to generate).</p>;
  const cells: [string, string][] = [
    ["Total return", `${fmt(s.total_return_pct)}%`],
    ["CAGR", `${fmt(s.cagr_pct)}%`],
    ["Sharpe (daily)", fmt(s.sharpe)],
    ["Sortino (daily)", fmt(s.sortino)],
    ["Calmar", fmt(s.calmar_ratio)],
    ["Ann. Vol", s.annualized_vol_pct !== undefined ? `${fmt(s.annualized_vol_pct)}%` : "—"],
    ["Alpha (ann.)", s.alpha_annual_pct !== undefined && s.alpha_annual_pct !== null ? `${fmt(s.alpha_annual_pct)}%` : "—"],
    ["Beta", fmt(s.beta)],
    ["Max DD", `${fmt(s.max_drawdown_pct)}%`],
    ["Max DD ₹", fmt(s.max_drawdown_inr, 0)],
    ["Win rate", `${fmt(s.win_rate_pct, 1)}%`],
    ["Profit factor", s.profit_factor === null ? "∞" : fmt(s.profit_factor)],
    ["Payoff ratio", s.payoff_ratio === null ? "∞" : fmt(s.payoff_ratio)],
    ["Expectancy ₹", fmt(s.expectancy_inr)],
    ["Avg win ₹", fmt(s.avg_win_inr, 0)],
    ["Avg loss ₹", fmt(s.avg_loss_inr, 0)],
    ["Recovery", fmt(s.recovery_factor)],
    ["Trades", String(s.n_trades ?? "—")],
    ["Max streaks", s.max_consec_wins !== undefined ? `${s.max_consec_wins}W / ${s.max_consec_losses ?? 0}L` : "—"],
    ["Avg hold (d)", fmt(s.avg_holding_days)],
    ["Exposure", `${fmt(s.exposure_pct, 1)}%`],
    ["Total costs ₹", fmt(s.total_costs_inr, 0)],
  ];
  return (
    <div className="metrics">
      {cells.map(([k, v]) => (
        <div key={k}>
          <span className="muted">{k}</span>
          <strong>{v}</strong>
        </div>
      ))}
    </div>
  );
}

/* ---------- trades table (search + side filter + pagination + hold/return) ---------- */

function formatHold(entryTs?: string, exitTs?: string): string {
  if (!entryTs || !exitTs) return "—";
  const mins = Math.max(0, Math.round((new Date(exitTs).getTime() - new Date(entryTs).getTime()) / 60_000));
  if (!Number.isFinite(mins)) return "—";
  if (mins >= 1440) return `${(mins / 1440).toFixed(1)}d`;
  if (mins >= 60) return `${(mins / 60).toFixed(1)}h`;
  return `${mins}m`;
}

function tradeReturnPct(t: Trade): number | null {
  if (!t.entry_price || !t.quantity) return null;
  const notional = Math.abs(t.entry_price * t.quantity);
  return notional > 0 ? (t.net_pnl / notional) * 100 : null;
}

function TradesTable({ trades, totalCount }: { trades: Trade[]; totalCount?: number }) {
  const [query, setQuery] = useState("");
  const [sideFilter, setSideFilter] = useState("ALL");
  const [page, setPage] = useState(0);
  const PAGE_SIZE = 25;

  const q = query.trim().toLowerCase();
  const filtered = trades.filter((t) => {
    if (sideFilter !== "ALL" && t.side !== sideFilter) return false;
    if (!q) return true;
    return (
      String(t.symbol ?? "").toLowerCase().includes(q) ||
      String(t.tag ?? "").toLowerCase().includes(q) ||
      String(t.reason ?? "").toLowerCase().includes(q)
    );
  });

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages - 1);
  const pageRows = filtered.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);

  if (!trades.length) return <p className="muted">No trades yet.</p>;
  return (
    <div>
      <div className="table-controls">
        <input
          type="search"
          placeholder="Filter symbol, tag, or reason..."
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setPage(0);
          }}
        />
        <div className="subnav">
          {["ALL", "BUY", "SELL"].map((s) => (
            <button
              key={s}
              className={sideFilter === s ? "tab active" : "tab"}
              onClick={() => {
                setSideFilter(s);
                setPage(0);
              }}
            >
              {s}
            </button>
          ))}
        </div>
        <span className="muted">
          Showing {pageRows.length} of {filtered.length}
          {totalCount && totalCount > trades.length ? ` (capped to latest ${trades.length} of ${totalCount})` : ""}
        </span>
      </div>
      <table>
        <thead>
          <tr>
            <th>Symbol</th><th>Tag</th><th>Mode</th><th>Side</th><th>Qty</th>
            <th>Entry</th><th>Exit</th><th>Hold</th><th>Ret %</th>
            <th>Gross PnL</th><th>Costs</th><th>Net PnL</th><th>Reason</th>
          </tr>
        </thead>
        <tbody>
          {pageRows.map((t, i) => {
            const ret = tradeReturnPct(t);
            return (
              <tr key={`${t.symbol}-${t.exit_ts}-${i}`}>
                <td>{t.symbol ?? "—"}</td>
                <td>{t.tag ?? "—"}</td>
                <td>{t.mode ?? "backtest"}</td>
                <td>{t.side ?? "—"}</td>
                <td>{t.quantity ?? "—"}</td>
                <td>{fmt(t.entry_price)}</td>
                <td>{fmt(t.exit_price)}</td>
                <td>{formatHold(t.entry_ts, t.exit_ts)}</td>
                <td className={(ret ?? 0) >= 0 ? "pos" : "neg"}>{ret !== null ? `${fmt(ret)}%` : "—"}</td>
                <td>{fmt(t.gross_pnl, 0)}</td>
                <td>{fmt(t.costs)}</td>
                <td className={(t.net_pnl ?? 0) >= 0 ? "pos" : "neg"}>{fmt(t.net_pnl, 0)}</td>
                <td>{t.reason ?? "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {totalPages > 1 && (
        <div className="pager">
          <button className="tab" disabled={safePage === 0} onClick={() => setPage((p) => Math.max(0, p - 1))}>
            Prev
          </button>
          <span className="muted">Page {safePage + 1} / {totalPages}</span>
          <button
            className="tab"
            disabled={safePage >= totalPages - 1}
            onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
          >
            Next
          </button>
        </div>
      )}
    </div>
  );
}

/* ---------- fills, orders, rejections, positions ---------- */

function FillsTable({ fills }: { fills: FillRecord[] }) {
  if (!fills.length) return <p className="muted">No fills logged yet.</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>TS</th><th>Strategy</th><th>Mode</th><th>Symbol</th><th>Side</th>
          <th>Qty</th><th>Price</th><th>Costs</th><th>Reason</th>
        </tr>
      </thead>
      <tbody>
        {fills.map((f, i) => (
          <tr key={i}>
            <td>{f.ts ? String(f.ts).slice(0, 19) : "—"}</td>
            <td>{f.strategy ?? "—"}</td>
            <td>{f.mode ?? "—"}</td>
            <td>{f.symbol ?? "—"}</td>
            <td>{f.side ?? "—"}</td>
            <td>{f.quantity ?? "—"}</td>
            <td>{fmt(f.price)}</td>
            <td>{fmt(f.costs)}</td>
            <td>{f.reason ?? "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function OrdersTable({ orders }: { orders: OrderRecord[] }) {
  if (!orders.length) return <p className="muted">No orders logged yet.</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>TS</th><th>Strategy</th><th>Mode</th><th>Symbol</th><th>Side</th>
          <th>Qty</th><th>Type</th><th>Status</th><th>Reason</th>
        </tr>
      </thead>
      <tbody>
        {orders.map((o, i) => (
          <tr key={i}>
            <td>{o.ts ? String(o.ts).slice(0, 19) : "—"}</td>
            <td>{o.strategy ?? "—"}</td>
            <td>{o.mode ?? "—"}</td>
            <td>{o.symbol ?? "—"}</td>
            <td>{o.side ?? "—"}</td>
            <td>{o.quantity ?? "—"}</td>
            <td>{o.order_type ?? "—"}</td>
            <td className={o.status === "rejected" ? "neg" : o.status === "filled" ? "pos" : ""}>{o.status ?? "—"}</td>
            <td>{o.reason ?? "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PositionsPanel({ state }: { state: PositionsState | null }) {
  const heartbeats: HeartbeatRecord[] = state?.heartbeats ?? [];
  const positions: LivePosition[] = state?.positions ?? [];
  return (
    <div className="stack">
      <div>
        <h2>Live Engine Heartbeats</h2>
        {!heartbeats.length ? (
          <p className="muted">No active loop heartbeat snapshots (`algod run` writes `data/journal/heartbeat-*.json`).</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Strategy</th><th>Mode</th><th>Status</th><th>PID</th><th>Updated</th>
                <th>Cash</th><th>Equity</th><th>Day PnL</th><th>Pending</th><th>Kill Switch</th>
              </tr>
            </thead>
            <tbody>
              {heartbeats.map((h) => (
                <tr key={`${h.strategy}-${h.mode}`}>
                  <td>{h.strategy}</td>
                  <td>{h.mode}</td>
                  <td className={h.status === "running" ? "pos" : "muted"}>{h.status}</td>
                  <td>{h.pid}</td>
                  <td>{String(h.ts).slice(0, 19)}</td>
                  <td>₹{fmt(h.cash, 0)}</td>
                  <td>₹{fmt(h.equity, 0)}</td>
                  <td className={h.daily_pnl >= 0 ? "pos" : "neg"}>₹{fmt(h.daily_pnl, 0)}</td>
                  <td>{h.pending_orders}</td>
                  <td className={h.kill_switch ? "neg" : "pos"}>{h.kill_switch ? "TRIGGERED" : "armed"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div>
        <h2>Open Positions</h2>
        {!positions.length ? (
          <p className="muted">No open positions in active heartbeats.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Strategy</th><th>Mode</th><th>Symbol</th><th>Qty</th><th>Avg Entry</th>
                <th>LTP</th><th>Stop</th><th>Unrealized PnL</th><th>Product</th><th>Tag</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((p) => (
                <tr key={`${p.strategy}-${p.mode}-${p.symbol}`}>
                  <td>{p.strategy}</td>
                  <td>{p.mode}</td>
                  <td>{p.symbol}</td>
                  <td>{p.quantity}</td>
                  <td>{fmt(p.avg_price)}</td>
                  <td>{fmt(p.ltp)}</td>
                  <td>{p.stop !== null && p.stop !== undefined ? fmt(p.stop) : "—"}</td>
                  <td className={p.unrealized_pnl >= 0 ? "pos" : "neg"}>₹{fmt(p.unrealized_pnl, 0)}</td>
                  <td>{p.product}</td>
                  <td>{p.tag}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

/* ---------- comparison, validation & strategy overview ---------- */

function ComparisonTable({ rows }: { rows: ComparisonRow[] }) {
  if (!rows.length) return <p className="muted">No comparison CSV found (run `algod compare` or `algod demo`).</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>Strategy</th><th>Score</th><th>Return %</th><th>Sharpe</th><th>Sortino</th>
          <th>Max DD %</th><th>Win %</th><th>PF</th><th>Expectancy ₹</th><th>Trades</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            <td>{r.strategy}</td>
            <td>{fmt(r.score, 4)}</td>
            <td className={(r.total_return_pct ?? 0) >= 0 ? "pos" : "neg"}>{fmt(r.total_return_pct)}%</td>
            <td>{fmt(r.sharpe)}</td>
            <td>{fmt(r.sortino)}</td>
            <td>{fmt(r.max_drawdown_pct)}%</td>
            <td>{fmt(r.win_rate_pct, 1)}%</td>
            <td>{r.profit_factor === null ? "∞" : fmt(r.profit_factor)}</td>
            <td>{fmt(r.expectancy_inr, 0)}</td>
            <td>{r.n_trades}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ValidationView({ reports }: { reports: ValidationReport[] }) {
  if (!reports.length) {
    return <p className="muted">No validation reports saved yet (run `algod validate &lt;strategy&gt;`).</p>;
  }
  return (
    <div className="stack">
      {reports.map((r) => (
        <div key={r.name} className="strategy-card">
          <div className="strategy-head">
            <strong>{r.name}</strong>
            <span className={`pill ${r.verdict === "PASS" ? "pos" : "neg"}`}>
              {r.verdict} · {r.n_trades} trades · score {fmt(r.selection_score, 3)}
            </span>
          </div>
          {r.overall && <MetricsGrid s={r.overall} />}
          {r.regimes && Object.keys(r.regimes).length > 0 && (
            <table>
              <thead>
                <tr><th>Regime</th><th>Days</th><th>Ann. Return %</th><th>Sharpe</th><th>Max DD %</th></tr>
              </thead>
              <tbody>
                {Object.entries(r.regimes).map(([reg, st]) => (
                  <tr key={reg}>
                    <td>{reg}</td>
                    <td>{st.n_days ?? "—"}</td>
                    <td>{fmt(st.ann_return_pct)}</td>
                    <td>{fmt(st.sharpe)}</td>
                    <td>{fmt(st.max_drawdown_pct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ))}
    </div>
  );
}

function StrategiesOverview({ items }: { items: StrategyScenario[] }) {
  if (!items.length) return <p className="muted">No strategy configs found under config/.</p>;
  return (
    <div className="strategy-grid">
      {items.map((s) => (
        <div key={s.config_file} className="strategy-card">
          <div className="strategy-head">
            <strong>{s.strategy}</strong>
            <span className="pill">{s.timeframe} · {s.mode}</span>
          </div>
          <p className="muted">
            Capital ₹{fmt(s.capital, 0)} · Window {s.entry_start}–{s.entry_end} · Square-off {s.square_off} ·
            Overnight: {s.allow_overnight ? "yes" : "no"}
          </p>
          <p className="muted">
            Limits — Max notional/trade: {s.max_notional_per_trade ? `₹${fmt(s.max_notional_per_trade, 0)}` : "₹250,000"} ·
            Daily loss cap: {s.max_loss_per_day_inr ? `₹${fmt(s.max_loss_per_day_inr, 0)}` : "default (2%)"} ·
            Max qty: {s.max_order_qty ?? "default"} · Max pos: {s.max_positions ?? "unlimited"}
          </p>
          <p className="muted">
            Symbols: {s.symbols.map((sym) => `${sym.symbol} (${sym.instrument}×${sym.lot_size})`).join(", ")}
          </p>
          {Object.keys(s.params ?? {}).length > 0 && (
            <p className="muted">
              Params: {Object.entries(s.params).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ")}
            </p>
          )}
        </div>
      ))}
    </div>
  );
}

/* ---------- app ---------- */

type ViewTab = "backtest" | "journal" | "comparison" | "validation" | "strategies";
type Mode = "all" | "paper" | "live";
type JournalSubTab = "trades" | "fills" | "orders" | "positions" | "rejections";

export default function App() {
  const [names, setNames] = useState<string[]>([]);
  const [active, setActive] = useState<string>("");
  const [tab, setTab] = useState<ViewTab>("backtest");
  const [journalSub, setJournalSub] = useState<JournalSubTab>("trades");
  const [trades, setTrades] = useState<Trade[]>([]);
  const [equity, setEquity] = useState<EquityPoint[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [journalState, setJournalState] = useState<JournalState | null>(null);
  const [positionsState, setPositionsState] = useState<PositionsState | null>(null);
  const [compRows, setCompRows] = useState<ComparisonRow[]>([]);
  const [valReports, setValReports] = useState<ValidationReport[]>([]);
  const [strategyConfigs, setStrategyConfigs] = useState<StrategyScenario[]>([]);
  const [opsStatus, setOpsStatus] = useState<Status | null>(null);
  const [mode, setMode] = useState<Mode>("all");
  const [error, setError] = useState<string>("");

  const load = useCallback(() => {
    api
      .listBacktests()
      .then((list) => {
        setNames(list);
        setActive((prev) => prev || (list.length ? list[list.length - 1] : ""));
      })
      .catch(() => setError("API unreachable — start it with: uvicorn algo_dashboard.api:app --port 8000"));
    api.journalState(mode).then(setJournalState).catch(() => setJournalState(null));
    api.positions(mode).then(setPositionsState).catch(() => setPositionsState(null));
    api.comparison().then(setCompRows).catch(() => setCompRows([]));
    api.validation().then(setValReports).catch(() => setValReports([]));
    api.strategies().then(setStrategyConfigs).catch(() => setStrategyConfigs([]));
    api.status().then(setOpsStatus).catch(() => setOpsStatus(null));
  }, [mode]);

  useEffect(() => {
    load();
    const id = setInterval(load, 30_000);
    return () => clearInterval(id);
  }, [load]);

  useEffect(() => {
    if (!active) return;
    Promise.all([
      api.trades(active),
      api.equity(active),
      api.summary(active).catch(() => null),
    ])
      .then(([t, e, s]) => {
        setTrades(t);
        setEquity(e);
        setSummary(s);
        setError("");
      })
      .catch((err) => setError(String(err)));
  }, [active]);

  const journalTrades = journalState?.trades ?? [];
  const shownTrades = tab === "journal" ? journalTrades : trades;

  const btWins = trades.filter((t) => (t.net_pnl ?? 0) > 0).length;
  const kpiTrades = tab === "journal" ? (journalState?.kpis?.n_trades ?? journalTrades.length) : trades.length;
  const kpiWinRate =
    tab === "journal"
      ? (journalState?.kpis?.win_rate_pct ?? (journalTrades.length ? (journalTrades.filter((t) => (t.net_pnl ?? 0) > 0).length / journalTrades.length) * 100 : 0))
      : trades.length
      ? (btWins / trades.length) * 100
      : 0;
  const kpiNetPnl =
    tab === "journal"
      ? (journalState?.kpis?.net_pnl ?? journalTrades.reduce((s, t) => s + (t.net_pnl ?? 0), 0))
      : trades.reduce((s, t) => s + (t.net_pnl ?? 0), 0);
  const kpiCosts =
    tab === "journal"
      ? (journalState?.kpis?.total_costs ?? journalTrades.reduce((s, t) => s + (t.costs ?? 0), 0))
      : trades.reduce((s, t) => s + (t.costs ?? 0), 0);

  let cumEq = 0;
  const liveCurve: EquityPoint[] = (journalState?.daily_pnl ?? []).map((d) => {
    cumEq += d.net_pnl ?? 0;
    return { timestamp: String(d.exit_ts ?? ""), equity: cumEq };
  });

  const dataEntries = Object.entries(opsStatus?.data_latest ?? {});
  const hasDemoRun = names.some((n) => n.startsWith("demo") || n.startsWith("DEMO")) || dataEntries.some(([k]) => k.startsWith("DEMO-"));
  const staleThresholdMs = 5 * 86_400_000;
  const nowMs = Date.now();
  const staleSeries = dataEntries.filter(([, ts]) => {
    const parsed = new Date(ts).getTime();
    return Number.isFinite(parsed) && nowMs - parsed > staleThresholdMs;
  });

  return (
    <main>
      <header>
        <h1>Algo Dashboard</h1>
        <nav>
          {names.map((n) => (
            <button
              key={n}
              className={tab === "backtest" && n === active ? "tab active" : "tab"}
              onClick={() => {
                setTab("backtest");
                setActive(n);
              }}
            >
              {n}
            </button>
          ))}
          <button className={tab === "comparison" ? "tab active" : "tab"} onClick={() => setTab("comparison")}>
            comparison
          </button>
          <button className={tab === "validation" ? "tab active" : "tab"} onClick={() => setTab("validation")}>
            validation
          </button>
          <button className={tab === "strategies" ? "tab active" : "tab"} onClick={() => setTab("strategies")}>
            strategies &amp; risk
          </button>
          <button className={tab === "journal" ? "tab active" : "tab"} onClick={() => setTab("journal")}>
            live journal
          </button>
        </nav>
      </header>

      {error && <p className="error">{error}</p>}

      {opsStatus && (
        <section className="ops-bar muted">
          <span>Store datasets: {dataEntries.length}</span>
          <span>Journal trades: {opsStatus.n_trades}</span>
          <span>Last trade: {opsStatus.last_trade_ts ? opsStatus.last_trade_ts.slice(0, 19) : "none"}</span>
          <span className={opsStatus.rejections > 0 ? "neg" : ""}>
            Order rejections: {opsStatus.rejections}
          </span>
          {staleSeries.length > 0 && <span className="neg">Stale series: {staleSeries.length}</span>}
          {hasDemoRun && <span className="pill">SYNTHETIC DEMO PRESENT</span>}
        </section>
      )}

      {(tab === "backtest" || tab === "journal") && (
        <section className="stats">
          <div>
            <span className="muted">Trades</span>
            <strong>{kpiTrades}</strong>
          </div>
          <div>
            <span className="muted">Win rate</span>
            <strong>{fmt(kpiWinRate, 1)}%</strong>
          </div>
          <div>
            <span className="muted">Net PnL</span>
            <strong className={kpiNetPnl >= 0 ? "pos" : "neg"}>₹{fmt(kpiNetPnl, 0)}</strong>
          </div>
          <div>
            <span className="muted">Total Costs</span>
            <strong>₹{fmt(kpiCosts, 0)}</strong>
          </div>
          {tab === "journal" && (
            <div className="mode-filter">
              {(["all", "paper", "live"] as Mode[]).map((m) => (
                <button key={m} className={mode === m ? "tab active" : "tab"} onClick={() => setMode(m)}>
                  {m}
                </button>
              ))}
            </div>
          )}
        </section>
      )}

      {tab === "backtest" && (
        <>
          <section>
            <h2>Performance</h2>
            <MetricsGrid s={summary} />
          </section>
          <section>
            <h2>Equity &amp; drawdown</h2>
            <EquityChart points={equity} />
          </section>
          <section>
            <h2>Trades</h2>
            <TradesTable trades={shownTrades} />
          </section>
        </>
      )}

      {tab === "comparison" && (
        <section>
          <h2>Strategy Comparison Leaderboard</h2>
          <ComparisonTable rows={compRows} />
        </section>
      )}

      {tab === "validation" && (
        <section>
          <h2>Walk-Forward &amp; Regime Validation</h2>
          <ValidationView reports={valReports} />
        </section>
      )}

      {tab === "strategies" && (
        <>
          <section>
            <h2>Configured Strategies &amp; Risk Limits</h2>
            <StrategiesOverview items={strategyConfigs} />
          </section>
          <section>
            <h2>Data Store Freshness</h2>
            {dataEntries.length ? (
              <table>
                <thead>
                  <tr><th>Series</th><th>Latest Bar</th><th>Status</th></tr>
                </thead>
                <tbody>
                  {dataEntries.map(([k, v]) => {
                    const isStale = Number.isFinite(new Date(v).getTime()) && nowMs - new Date(v).getTime() > staleThresholdMs;
                    return (
                      <tr key={k}>
                        <td>{k}</td>
                        <td>{v}</td>
                        <td className={isStale ? "neg" : "pos"}>{isStale ? "stale" : "fresh"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : (
              <p className="muted">No datasets in BarStore yet.</p>
            )}
          </section>
        </>
      )}

      {tab === "journal" && (
        <>
          <section>
            <h2>Cumulative Realized PnL &amp; Drawdown</h2>
            <EquityChart points={liveCurve} seedPeakZero />
          </section>
          <section>
            <div className="subnav">
              <button className={journalSub === "positions" ? "tab active" : "tab"} onClick={() => setJournalSub("positions")}>
                Positions ({positionsState?.positions.length ?? 0})
              </button>
              <button className={journalSub === "trades" ? "tab active" : "tab"} onClick={() => setJournalSub("trades")}>
                Trades ({journalState?.counts.trades ?? 0})
              </button>
              <button className={journalSub === "fills" ? "tab active" : "tab"} onClick={() => setJournalSub("fills")}>
                Fills ({journalState?.counts.fills ?? 0})
              </button>
              <button className={journalSub === "orders" ? "tab active" : "tab"} onClick={() => setJournalSub("orders")}>
                Orders ({journalState?.counts.orders ?? 0})
              </button>
              <button className={journalSub === "rejections" ? "tab active" : "tab"} onClick={() => setJournalSub("rejections")}>
                Rejections ({opsStatus?.rejections ?? 0})
              </button>
            </div>
            {journalSub === "positions" && <PositionsPanel state={positionsState} />}
            {journalSub === "trades" && <TradesTable trades={shownTrades} totalCount={journalState?.counts.trades} />}
            {journalSub === "fills" && <FillsTable fills={journalState?.fills ?? []} />}
            {journalSub === "orders" && <OrdersTable orders={journalState?.orders ?? []} />}
            {journalSub === "rejections" && <OrdersTable orders={opsStatus?.recent_rejections ?? []} />}
          </section>
        </>
      )}
    </main>
  );
}
