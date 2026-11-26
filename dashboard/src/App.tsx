import { useCallback, useEffect, useState } from "react";
import { api, fmt, EquityPoint, Summary, Trade } from "./api";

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
  const ddMax = Math.max(...dd, 1);

  const W = 800;
  const H = 220;
  const DH = 70;
  const xOf = (p: EquityPoint) => ((new Date(p.timestamp).getTime() - t0) / tSpan) * W;
  const yOf = (v: number) => H - ((v - min) / span) * H;

  const eqPath = points.map((p, i) => `${i ? "L" : "M"}${xOf(p).toFixed(1)},${yOf(p.equity).toFixed(1)}`).join(" ");
  const ddPath =
    points.map((p, i) => `${i ? "L" : "M"}${xOf(p).toFixed(1)},${((dd[points.indexOf(p)] / ddMax) * DH).toFixed(1)}`).join(" ") +
    ` L${W},${DH} L0,${DH} Z`;

  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="curve" preserveAspectRatio="none">
        <polyline points={points.map((p) => `${xOf(p).toFixed(1)},${yOf(p.equity).toFixed(1)}`).join(" ")}
          fill="none" stroke="var(--accent)" strokeWidth="2" />
      </svg>
      <svg viewBox={`0 0 ${W} ${DH}`} className="curve-dd" preserveAspectRatio="none">
        <path d={ddPath} fill="rgba(240,97,109,0.25)" stroke="var(--neg)" strokeWidth="1" />
      </svg>
      <div className="axis-row muted">
        <span>{points[0].timestamp.slice(0, 10)}</span>
        <span>drawdown (₹{fmt(Math.min(...dd), 0)} max)</span>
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
    ["Max DD", `${fmt(s.max_drawdown_pct)}%`],
    ["Max DD ₹", fmt(s.max_drawdown_inr, 0)],
    ["Win rate", `${fmt(s.win_rate_pct, 1)}%`],
    ["Profit factor", fmt(s.profit_factor)],
    ["Expectancy ₹", fmt(s.expectancy_inr)],
    ["Trades", String(s.n_trades ?? "—")],
    ["Avg hold (d)", fmt(s.avg_holding_days)],
    ["Exposure", `${fmt(s.exposure_pct, 1)}%`],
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
          <th>Symbol</th><th>Side</th><th>Qty</th><th>Entry</th><th>Exit</th>
          <th>Net PnL</th><th>Costs</th><th>Reason</th>
        </tr>
      </thead>
      <tbody>
        {trades.map((t, i) => (
          <tr key={i}>
            <td>{t.symbol ?? "—"}</td>
            <td>{t.side ?? "—"}</td>
            <td>{t.quantity ?? "—"}</td>
            <td>{fmt(t.entry_price)}</td>
            <td>{fmt(t.exit_price)}</td>
            <td className={(t.net_pnl ?? 0) >= 0 ? "pos" : "neg"}>{fmt(t.net_pnl, 0)}</td>
            <td>{fmt(t.costs)}</td>
            <td>{t.reason ?? "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* ---------- app ---------- */

type Mode = "all" | "paper" | "live";

export default function App() {
  const [names, setNames] = useState<string[]>([]);
  const [active, setActive] = useState<string>("");
  const [trades, setTrades] = useState<Trade[]>([]);
  const [equity, setEquity] = useState<EquityPoint[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [journal, setJournal] = useState<Trade[]>([]);
  const [showJournal, setShowJournal] = useState(false);
  const [mode, setMode] = useState<Mode>("all");
  const [error, setError] = useState<string>("");

  const load = useCallback(() => {
    api.listBacktests().then((list) => {
      setNames(list);
      if (list.length && !active) setActive(list[list.length - 1]);
    }).catch(() => setError("API unreachable — start it with: uvicorn algo_dashboard.api:app --port 8000"));
    api.journalState().then((st) => setJournal(st.trades as Trade[])).catch(() => setJournal([]));
  }, [active]);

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
    ]).then(([t, e, s]) => {
      setTrades(t);
      setEquity(e);
      setSummary(s);
      setError("");
    }).catch((err) => setError(String(err)));
  }, [active]);

  const shownTrades = (showJournal ? journal : trades).filter(
    (t) => mode === "all" || (t.mode ?? "paper") === mode
  );
  const totalPnl = shownTrades.reduce((sum, t) => sum + (t.net_pnl ?? 0), 0);
  const wins = shownTrades.filter((t) => (t.net_pnl ?? 0) > 0).length;

  return (
    <main>
      <header>
        <h1>Algo Dashboard</h1>
        <nav>
          {names.map((n) => (
            <button key={n} className={!showJournal && n === active ? "tab active" : "tab"}
              onClick={() => { setShowJournal(false); setActive(n); }}>
              {n}
            </button>
          ))}
          <button className={showJournal ? "tab active" : "tab"} onClick={() => setShowJournal(true)}>
            live journal
          </button>
        </nav>
      </header>

      {error && <p className="error">{error}</p>}

      <section className="stats">
        <div><span className="muted">Trades</span><strong>{shownTrades.length}</strong></div>
        <div><span className="muted">Win rate</span>
          <strong>{shownTrades.length ? fmt((wins / shownTrades.length) * 100, 1) : "0"}%</strong></div>
        <div><span className="muted">Net PnL</span>
          <strong className={totalPnl >= 0 ? "pos" : "neg"}>₹{fmt(totalPnl, 0)}</strong></div>
        <div className="mode-filter">
          {(["all", "paper", "live"] as Mode[]).map((m) => (
            <button key={m} className={mode === m ? "tab active" : "tab"} onClick={() => setMode(m)}>
              {m}
            </button>
          ))}
        </div>
      </section>

      {!showJournal && (
        <>
          <section>
            <h2>Performance</h2>
            <MetricsGrid s={summary} />
          </section>
          <section>
            <h2>Equity &amp; drawdown</h2>
            <EquityChart points={equity} />
          </section>
        </>
      )}

      <section>
        <h2>{showJournal ? "Live / paper journal" : "Trades"}</h2>
        <TradesTable trades={shownTrades} />
      </section>
    </main>
  );
}
