import { useCallback, useEffect, useState } from "react";
import {
  api,
  ComparisonRow,
  EquityPoint,
  FillRecord,
  fmt,
  JournalState,
  OrderRecord,
  Status,
  StrategyScenario,
  Summary,
  Trade,
} from "./api";

/* ---------- chart: timestamp-scaled equity + drawdown ---------- */

function EquityChart({ points }: { points: EquityPoint[] }) {
  if (points.length < 2) return <p className="muted">No equity data.</p>;
  const t0 = new Date(points[0].timestamp).getTime();
  const t1 = new Date(points[points.length - 1].timestamp).getTime();
  const tSpan = t1 - t0 || 1;
  const values = points.map((p) => p.equity);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;

  let peak = -Infinity;
  const dd = values.map((v) => {
    peak = Math.max(peak, v);
    return peak - v;
  });
  const maxDdInr = Math.max(...dd);
  const ddScale = Math.max(maxDdInr, 1);

  const W = 800;
  const H = 220;
  const DH = 70;
  const xOf = (p: EquityPoint) => ((new Date(p.timestamp).getTime() - t0) / tSpan) * W;
  const yOf = (v: number) => H - ((v - min) / span) * H;

  const ddPath =
    points.map((p, i) => `${i ? "L" : "M"}${xOf(p).toFixed(1)},${((dd[i] / ddScale) * DH).toFixed(1)}`).join(" ") +
    ` L${W},${DH} L0,${DH} Z`;

  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="curve" preserveAspectRatio="none">
        <polyline
          points={points.map((p) => `${xOf(p).toFixed(1)},${yOf(p.equity).toFixed(1)}`).join(" ")}
          fill="none"
          stroke="var(--accent)"
          strokeWidth="2"
        />
      </svg>
      <svg viewBox={`0 0 ${W} ${DH}`} className="curve-dd" preserveAspectRatio="none">
        <path d={ddPath} fill="rgba(240,97,109,0.25)" stroke="var(--neg)" strokeWidth="1" />
      </svg>
      <div className="axis-row muted">
        <span>{points[0].timestamp.slice(0, 10)}</span>
        <span>drawdown (₹{fmt(maxDdInr, 0)} max)</span>
        <span>{points[points.length - 1].timestamp.slice(0, 10)}</span>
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

/* ---------- trades table ---------- */

function TradesTable({ trades }: { trades: Trade[] }) {
  if (!trades.length) return <p className="muted">No trades yet.</p>;
  return (
    <table>
      <thead>
        <tr>
          <th>Symbol</th><th>Tag</th><th>Mode</th><th>Side</th><th>Qty</th>
          <th>Entry</th><th>Exit</th><th>Entry TS</th><th>Exit TS</th>
          <th>Gross PnL</th><th>Costs</th><th>Net PnL</th><th>Reason</th>
        </tr>
      </thead>
      <tbody>
        {trades.map((t, i) => (
          <tr key={i}>
            <td>{t.symbol ?? "—"}</td>
            <td>{t.tag ?? "—"}</td>
            <td>{t.mode ?? "backtest"}</td>
            <td>{t.side ?? "—"}</td>
            <td>{t.quantity ?? "—"}</td>
            <td>{fmt(t.entry_price)}</td>
            <td>{fmt(t.exit_price)}</td>
            <td>{t.entry_ts ? String(t.entry_ts).slice(0, 16) : "—"}</td>
            <td>{t.exit_ts ? String(t.exit_ts).slice(0, 16) : "—"}</td>
            <td>{fmt(t.gross_pnl, 0)}</td>
            <td>{fmt(t.costs)}</td>
            <td className={(t.net_pnl ?? 0) >= 0 ? "pos" : "neg"}>{fmt(t.net_pnl, 0)}</td>
            <td>{t.reason ?? "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* ---------- fills & orders blotters ---------- */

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

/* ---------- comparison leaderboard & strategy overview ---------- */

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
            Max notional/trade: {s.max_notional_per_trade ? `₹${fmt(s.max_notional_per_trade, 0)}` : "default (₹250k)"}
          </p>
          <p className="muted">
            Symbols: {s.symbols.map((sym) => `${sym.symbol} (${sym.instrument}×${sym.lot_size})`).join(", ")}
          </p>
        </div>
      ))}
    </div>
  );
}

/* ---------- app ---------- */

type ViewTab = "backtest" | "journal" | "comparison" | "strategies";
type Mode = "all" | "paper" | "live";
type JournalSubTab = "trades" | "fills" | "orders";

export default function App() {
  const [names, setNames] = useState<string[]>([]);
  const [active, setActive] = useState<string>("");
  const [tab, setTab] = useState<ViewTab>("backtest");
  const [journalSub, setJournalSub] = useState<JournalSubTab>("trades");
  const [trades, setTrades] = useState<Trade[]>([]);
  const [equity, setEquity] = useState<EquityPoint[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [journalState, setJournalState] = useState<JournalState | null>(null);
  const [compRows, setCompRows] = useState<ComparisonRow[]>([]);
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
    api.journalState().then(setJournalState).catch(() => setJournalState(null));
    api.comparison().then(setCompRows).catch(() => setCompRows([]));
    api.strategies().then(setStrategyConfigs).catch(() => setStrategyConfigs([]));
    api.status().then(setOpsStatus).catch(() => setOpsStatus(null));
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 30_000); // auto-refresh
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
  const shownTrades =
    tab === "journal"
      ? journalTrades.filter((t) => mode === "all" || t.mode === mode)
      : trades;
  const totalPnl = shownTrades.reduce((sum, t) => sum + (t.net_pnl ?? 0), 0);
  const totalCosts = shownTrades.reduce((sum, t) => sum + (t.costs ?? 0), 0);
  const wins = shownTrades.filter((t) => (t.net_pnl ?? 0) > 0).length;

  // Build cumulative daily PnL equity series for live journal view
  let cumEq = 0;
  const liveCurve: EquityPoint[] = (journalState?.daily_pnl ?? []).map((d) => {
    cumEq += d.net_pnl ?? 0;
    return { timestamp: String(d.exit_ts ?? ""), equity: cumEq };
  });

  const dataEntries = Object.entries(opsStatus?.data_latest ?? {});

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
        </section>
      )}

      {(tab === "backtest" || tab === "journal") && (
        <section className="stats">
          <div>
            <span className="muted">Trades</span>
            <strong>{shownTrades.length}</strong>
          </div>
          <div>
            <span className="muted">Win rate</span>
            <strong>{shownTrades.length ? fmt((wins / shownTrades.length) * 100, 1) : "0"}%</strong>
          </div>
          <div>
            <span className="muted">Net PnL</span>
            <strong className={totalPnl >= 0 ? "pos" : "neg"}>₹{fmt(totalPnl, 0)}</strong>
          </div>
          <div>
            <span className="muted">Total Costs</span>
            <strong>₹{fmt(totalCosts, 0)}</strong>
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
                  <tr><th>Series</th><th>Latest Bar</th></tr>
                </thead>
                <tbody>
                  {dataEntries.map(([k, v]) => (
                    <tr key={k}><td>{k}</td><td>{v}</td></tr>
                  ))}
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
            <EquityChart points={liveCurve} />
          </section>
          <section>
            <div className="subnav">
              <button className={journalSub === "trades" ? "tab active" : "tab"} onClick={() => setJournalSub("trades")}>
                Trades ({shownTrades.length})
              </button>
              <button className={journalSub === "fills" ? "tab active" : "tab"} onClick={() => setJournalSub("fills")}>
                Fills ({journalState?.counts.fills ?? 0})
              </button>
              <button className={journalSub === "orders" ? "tab active" : "tab"} onClick={() => setJournalSub("orders")}>
                Orders ({journalState?.counts.orders ?? 0})
              </button>
            </div>
            {journalSub === "trades" && <TradesTable trades={shownTrades} />}
            {journalSub === "fills" && <FillsTable fills={journalState?.fills ?? []} />}
            {journalSub === "orders" && <OrdersTable orders={journalState?.orders ?? []} />}
          </section>
        </>
      )}
    </main>
  );
}
