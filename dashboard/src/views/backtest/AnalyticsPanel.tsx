import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { sparkPoints, zeroLineY } from "./spark";
import { Loading } from "../../components/ui/States";
import { decCmp, fmtDec } from "../../utils/decimal";

const n = (v: number | null | undefined, d = 2) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(d));
const money = (v: string | number | null | undefined) => fmtDec(v, { dp: 0 });
const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="kpi-box">
      <div className="kpi-label">{label}</div>
      <div className="kpi-val">{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

function Spark({ values, label }: { values: number[]; label: string }) {
  const W = 800;
  const H = 70;
  const pts = sparkPoints(values, W, H);
  const zero = zeroLineY(values, H);
  if (!pts) return <div className="mono muted">NOT ENOUGH DATA FOR A ROLLING WINDOW.</div>;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={label}>
      {zero !== null && <line x1="0" x2={W} y1={zero} y2={zero} stroke="var(--border, #333)" strokeDasharray="4 4" />}
      <polyline fill="none" stroke="var(--cyan, #4fd1c5)" strokeWidth="1.5" points={pts} />
    </svg>
  );
}

/** Post-run analytics for a finished backtest (BT-12): rolling risk, benchmark-relative, regimes, MAE/MFE, costs. */
export function AnalyticsPanel({ runId }: { runId: string }) {
  const [window, setWindow] = useState("63");
  const w = Number(window);
  const ok = Number.isInteger(w) && w >= 2 && w <= 500;
  const q = useQuery({
    queryKey: ["v1", "bt", runId, "analytics", ok ? w : 63],
    queryFn: () => v1.backtestAnalytics(runId, ok ? w : 63),
    enabled: ok,
  });
  const a = q.data;
  return (
    <div data-testid="analytics" className="stack">
      <div className="u-d-flex u-gap-10px u-ai-flex-end">
        <div className="muted mono fs-micro">ANALYTICS</div>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("ROLLING WINDOW (days)")}
          <input className="input u-w-90px" inputMode="numeric" value={window} onChange={(e) => setWindow(e.target.value)} />
        </label>
        {!ok && <span className="mono muted">2–500</span>}
      </div>
      {q.isPending && ok && <Loading />}
      {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
      {a && (
        <>
          {a.es_95_pct !== undefined && a.es_95_pct !== null && (
            <div className="grid-4">
              <Tile label="EXPECTED SHORTFALL (95%)" value={`${n(a.es_95_pct)}%`} sub="mean loss in worst 5% of days" />
            </div>
          )}
          <div>
            {lbl(`ROLLING ${w}-DAY SHARPE (excess of risk-free)`)}
            <Spark values={a.rolling.map((p) => p.sharpe)} label="Rolling Sharpe" />
            {lbl(`ROLLING ${w}-DAY VOLATILITY % (annualised)`)}
            <Spark values={a.rolling.map((p) => p.vol_pct)} label="Rolling volatility" />
          </div>

          {a.benchmark ? (
            <div className="grid-4">
              <Tile label="BETA" value={n(a.benchmark.beta)} sub={`${a.benchmark.n_days} overlapping days`} />
              <Tile label="ALPHA % / YR" value={n(a.benchmark.alpha_annual_pct)} />
              <Tile label="CORRELATION" value={n(a.benchmark.correlation)} />
              <Tile label="TRACKING ERROR %" value={n(a.benchmark.tracking_error_pct)} sub={`information ratio ${n(a.benchmark.information_ratio)}`} />
              <Tile label="UP / DOWN CAPTURE" value={`${n(a.benchmark.up_capture)} / ${n(a.benchmark.down_capture)}`} sub="below 1 down-capture = loses less than the market" />
            </div>
          ) : (
            <div className="mono muted fs-chrome">Benchmark-relative stats need a BENCHMARK symbol in the setup (bars must be in the store).</div>
          )}

          {a.regimes.length > 0 && (
            <div>
              {lbl(`REGIMES — read from ${a.regime_source}`)}
              <table className="term-table">
                <thead><tr><th>DIMENSION</th><th>REGIME</th><th>DAYS</th><th>AVG DAY %</th><th>SHARPE</th><th>RETURN %</th><th>WIN DAYS %</th></tr></thead>
                <tbody>
                  {a.regimes.map((r) => (
                    <tr key={r.dimension + r.regime}>
                      <td className="mono">{r.dimension}</td><td className="mono">{r.regime}</td><td className="mono r">{r.days}</td>
                      <td className="mono r">{n(r.mean_daily_pct, 3)}</td><td className="mono r">{n(r.ann_sharpe)}</td>
                      <td className="mono r">{n(r.total_return_pct)}</td><td className="mono r">{n(r.win_day_pct, 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div>
            {lbl("COST ATTRIBUTION — frictionless P&L → what slippage and charges took")}
            <table className="term-table" data-testid="cost-table">
              <tbody>
                <tr><td className="mono">IDEAL P&amp;L (before slippage &amp; charges)</td><td className="mono r">{money(a.costs.ideal_pnl)}</td></tr>
                <tr><td className="mono">− slippage</td><td className="mono r">{money(a.costs.slippage_cost)}</td></tr>
                {Object.entries(a.costs.charges_by_type).filter(([, v]) => decCmp(v, "0") > 0).map(([k, v]) => (
                  <tr key={k}><td className="mono">− {k}</td><td className="mono r">{money(v)}</td></tr>
                ))}
                <tr><td className="mono"><b>NET P&amp;L</b></td><td className="mono r"><b>{money(a.costs.net_pnl)}</b></td></tr>
              </tbody>
            </table>
            <div className="mono muted fs-micro">
              {a.costs.friction_pct_of_ideal !== null
                ? `Friction ate ${n(a.costs.friction_pct_of_ideal, 1)}% of the ideal P&L over ${a.costs.n_fills} fills.`
                : "Slippage unknown — this run predates reference-price recording; re-run it for the full waterfall."}
            </div>
          </div>

          <div>
            {lbl("MAE / MFE — how far trades went against you / for you before closing")}
            {a.excursions.summary.n_trades === 0 ? (
              <div className="mono muted">NO TRADES WITH BARS TO MEASURE.</div>
            ) : (
              <>
                <div className="grid-4">
                  <Tile label="MEDIAN MAE %" value={n(a.excursions.summary.median_mae_pct)} sub="typical worst point of a trade" />
                  <Tile label="MEDIAN MFE %" value={n(a.excursions.summary.median_mfe_pct)} sub="typical best point" />
                  <Tile label="MEDIAN CAPTURE %" value={n(a.excursions.summary.median_capture_pct, 0)} sub="realised ÷ best available" />
                  <Tile label="WINNERS' MAE P90 %" value={n(a.excursions.summary.winners_mae_p90_pct)} sub="a stop tighter than this cuts 90% of winners" />
                </div>
                <div className="u-ov-auto u-maxh-220px u-mt-6px">
                  <table className="term-table">
                    <thead><tr><th>SYMBOL</th><th>SIDE</th><th>EXIT</th><th>NET P&amp;L</th><th>MAE %</th><th>MFE %</th><th>CAPTURE %</th></tr></thead>
                    <tbody>
                      {[...a.excursions.trades].sort((x, y) => (y.mae_pct ?? 0) - (x.mae_pct ?? 0)).slice(0, 25).map((t, i) => (
                        <tr key={i}>
                          <td className="mono">{t.symbol}</td><td className="mono">{t.side}</td><td className="mono">{String(t.exit_ts).slice(0, 10)}</td>
                          <td className={`mono r ${t.net_pnl >= 0 ? "pos" : "neg"}`}>{money(t.net_pnl)}</td>
                          <td className="mono r">{n(t.mae_pct)}</td><td className="mono r">{n(t.mfe_pct)}</td><td className="mono r">{n(t.capture_pct, 0)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}
