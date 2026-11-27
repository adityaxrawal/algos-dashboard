import { useEffect, useState } from "react";
import { Play, Pause, Square, Zap, RotateCcw, Save } from "lucide-react";
import { api } from "../api/client";
import { CandlestickChart } from "../components/charts/CandlestickChart";
import { useTerminalStore } from "../store/terminalStore";
import type { StrategyBarsResponse, StrategyMode, StrategyTabMode } from "../types/terminal";
import { fmtAge, fmtINR, fmtNum, fmtPct } from "../utils/format";

const STRATEGY_RULES: Record<
  string,
  { title: string; timeframe: string; rules: string[]; stateKeys: string[] }
> = {
  "s1-orb": {
    title: "S1: Opening Range Breakout (NIFTY 5m)",
    timeframe: "Intraday 5m · 09:20–14:30 · Square-off 15:00",
    rules: [
      "1. Capture Opening Range (OR) High/Low from 09:15–09:30 IST.",
      "2. Filter: OR width within [min_or_width_pct, max_or_width_pct] & |gap| <= max_gap_pct.",
      "3. Trigger: Breakout above OR High (Long) or below OR Low (Short) with volume surge.",
      "4. Exit: Opposite OR bound stop, target_r * risk target, or 15:00 EOD square-off.",
    ],
    stateKeys: ["or_high", "or_low", "or_ready", "long_done", "short_done", "stop", "target"],
  },
  "s2-vwap": {
    title: "S2: VWAP Mean Reversion (BANKNIFTY 5m)",
    timeframe: "Intraday 5m · 09:45–14:30 · Square-off 15:00",
    rules: [
      "1. Day-type filter: |gap| <= max_gap_pct, ADX(14) <= adx_max (range-bound regime).",
      "2. Compute causal session VWAP and ±2.0σ / ±0.5σ bands.",
      "3. Trigger: Fade extremes beyond ±2σ back toward session VWAP when RSI confirms.",
      "4. Exit: VWAP target, stop loss, max_trades_per_day cap, or 15:00 square-off.",
    ],
    stateKeys: ["vwap", "upper_band", "lower_band", "adx", "trades_today", "stop", "target"],
  },
  "s3-momentum": {
    title: "S3: Cross-Sectional Momentum Basket (NSE_EQ Daily)",
    timeframe: "Daily Swing 3–5d · Overnight CNC",
    rules: [
      "1. Rank NSE_EQ basket by 20-day volatility-normalized momentum & volume ratio.",
      "2. Regime filter: NIFTY vs 50-DMA (RISK-ON 1.0x vs RISK-OFF 0.5x exposure).",
      "3. Hold top_n names (up to capital_fraction), rebalance on holding_days / rank floor.",
      "4. Exit: Stop-loss cap (stop_pct_cap) or rank drops below exit_rank_floor.",
    ],
    stateKeys: ["regime", "held", "ranks", "rebalance_due"],
  },
  "s4-gap": {
    title: "S4: Gap Continuation / Fade (BANKNIFTY 5m)",
    timeframe: "Intraday 5m · 09:30–14:30 · Square-off 15:00",
    rules: [
      "1. Exclude macro/expiry event days from config/events.csv.",
      "2. Measure overnight gap % vs previous close at 09:15 open.",
      "3. Continuation if gap >= min_gap_pct holds above OR; Fade if gap >= min_fade_gap_pct reverses.",
      "4. Exit: stop_cap_pct stop, target_gap_mult target, or 15:00 square-off.",
    ],
    stateKeys: ["gap_pct", "regime", "entry_price", "stop", "target"],
  },
  "s5-squeeze": {
    title: "S5: TTM Squeeze Breakout (NSE_EQ Daily)",
    timeframe: "Daily Swing · Overnight CNC",
    rules: [
      "1. Detect Bollinger Bands (20, 2.0) compressed inside Keltner Channels (20, 1.5xATR).",
      "2. Require squeeze duration >= min_squeeze_sessions.",
      "3. Trigger: Expansion release with momentum direction.",
      "4. Exit: stop_atr_mult * ATR(14) trailing stop or holding_days time exit.",
    ],
    stateKeys: ["squeeze_counts", "held", "atr"],
  },
};

export function StrategyTerminalView() {
  const {
    deployments,
    selectedStrategy,
    selectedModeTab,
    setSelectedStrategy,
    setSelectedModeTab,
    paperJournal,
    liveJournal,
    backtestNames,
    backtestSummaries,
    controlWorker,
    refreshCore,
    showToast,
  } = useTerminalStore();

  const [barsResp, setBarsResp] = useState<StrategyBarsResponse | null>(null);
  const [selectedSymbol, setSelectedSymbol] = useState<string>("");
  const [configDraft, setConfigDraft] = useState<{
    capital: string;
    entry_start: string;
    entry_end: string;
    square_off: string;
    max_notional_per_trade: string;
    max_loss_per_day_inr: string;
    slippage_bps: string;
    paramsJson: string;
  } | null>(null);

  const strategies = Array.from(new Set(deployments.map((d) => d.strategy)));
  const activeExecMode: StrategyMode = selectedModeTab === "live" ? "live" : "paper";
  const dep = deployments.find(
    (d) => d.strategy === selectedStrategy && d.mode === activeExecMode
  );

  useEffect(() => {
    setSelectedSymbol("");
    api
      .strategyBars(selectedStrategy, undefined, undefined, 300)
      .then((res) => {
        setBarsResp(res);
        if (res.symbol) setSelectedSymbol(res.symbol);
      })
      .catch(() => setBarsResp(null));
  }, [selectedStrategy]);

  useEffect(() => {
    if (!selectedSymbol) return;
    api
      .strategyBars(selectedStrategy, selectedSymbol, undefined, 300)
      .then(setBarsResp)
      .catch(() => {});
  }, [selectedSymbol, selectedStrategy]);

  useEffect(() => {
    if (!dep) return;
    setConfigDraft({
      capital: String(dep.config.capital ?? 300000),
      entry_start: dep.config.entry_start ?? "09:20",
      entry_end: dep.config.entry_end ?? "14:30",
      square_off: dep.config.square_off ?? "15:00",
      max_notional_per_trade: String(dep.config.max_notional_per_trade ?? 250000),
      max_loss_per_day_inr: String(dep.config.max_loss_per_day_inr ?? 15000),
      slippage_bps: String(dep.config.slippage_bps ?? 5),
      paramsJson: JSON.stringify(dep.config.params || {}, null, 2),
    });
  }, [dep?.strategy, dep?.mode]);

  const rules = STRATEGY_RULES[selectedStrategy] || {
    title: selectedStrategy,
    timeframe: dep?.timeframe || "—",
    rules: [],
    stateKeys: [],
  };

  const journal = activeExecMode === "live" ? liveJournal : paperJournal;
  const stratOrders = (journal?.orders || []).filter((o) => o.strategy === selectedStrategy).slice(-30).reverse();
  const stratTrades = (journal?.trades || []).filter((t) => t.strategy === selectedStrategy).slice(-30).reverse();
  const stratBacktests = backtestNames.filter((n) => n.startsWith(selectedStrategy)).slice(-5).reverse();

  const saveConfig = async () => {
    if (!configDraft) return;
    try {
      const parsedParams = JSON.parse(configDraft.paramsJson);
      await api.updateDeploymentConfig(selectedStrategy, activeExecMode, {
        capital: Number(configDraft.capital),
        entry_start: configDraft.entry_start,
        entry_end: configDraft.entry_end,
        square_off: configDraft.square_off,
        max_notional_per_trade: Number(configDraft.max_notional_per_trade),
        max_loss_per_day_inr: Number(configDraft.max_loss_per_day_inr),
        slippage_bps: Number(configDraft.slippage_bps),
        params: parsedParams,
      });
      showToast(`Saved ${selectedStrategy} (${activeExecMode}) config`, "ok");
      await refreshCore();
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {/* Strategy & Mode Header */}
      <div className="panel">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "4px 8px", borderBottom: "1px solid var(--border)" }}>
          <div style={{ display: "flex", gap: 4 }}>
            {(strategies.length ? strategies : ["s1-orb", "s2-vwap", "s3-momentum", "s4-gap", "s5-squeeze"]).map((s) => (
              <button
                key={s}
                className={`btn btn-xs ${selectedStrategy === s ? "btn-amber" : ""}`}
                onClick={() => setSelectedStrategy(s)}
              >
                {s}
              </button>
            ))}
          </div>
          <div className="mono muted" style={{ fontSize: 11 }}>{rules.timeframe}</div>
        </div>

        <div className="tab-bar">
          {(["backtest", "paper", "live"] as StrategyTabMode[]).map((m) => (
            <button
              key={m}
              className={`tab-btn ${selectedModeTab === m ? "active" : ""}`}
              onClick={() => setSelectedModeTab(m)}
            >
              {m === "backtest" ? "BACKTEST" : m === "paper" ? "PAPER TRADING" : "LIVE TRADING"}
            </button>
          ))}
        </div>
      </div>

      {/* Main Split: Chart + Strategy Working Inspector */}
      <div className="grid-asymmetric">
        <div className="panel">
          <div className="panel-head">
            <span>PRICE &amp; INDICATOR OVERLAYS ({barsResp?.symbol || "—"} · {barsResp?.timeframe || "—"})</span>
            {barsResp?.symbols && barsResp.symbols.length > 1 && (
              <select
                className="select"
                value={selectedSymbol}
                onChange={(e) => setSelectedSymbol(e.target.value)}
              >
                {barsResp.symbols.map((sym) => (
                  <option key={sym} value={sym}>{sym}</option>
                ))}
              </select>
            )}
          </div>
          <div className="panel-body" style={{ padding: 0 }}>
            <CandlestickChart bars={barsResp?.bars || []} overlays={barsResp?.overlays || {}} height={330} />
          </div>
        </div>

        {/* How It Works & Live Signal State Machine */}
        <div className="panel">
          <div className="panel-head">
            <span>HOW IT WORKS &amp; LIVE SIGNAL STATE</span>
            <span className={`badge ${activeExecMode === "live" ? "badge-live" : "badge-paper"}`}>
              {selectedModeTab.toUpperCase()}
            </span>
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className="mono amber" style={{ fontWeight: 700 }}>{rules.title}</div>
            <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
              {rules.rules.map((r, i) => (
                <div key={i} className="mono" style={{ fontSize: 11, color: "var(--text-primary)" }}>{r}</div>
              ))}
            </div>

            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 6 }}>
              <div className="mono muted" style={{ fontSize: 10, marginBottom: 4 }}>
                LIVE TELEMETRY ({activeExecMode.toUpperCase()} · HB {fmtAge(dep?.heartbeat?.ts)})
              </div>
              <pre
                className="mono"
                style={{
                  margin: 0,
                  padding: 6,
                  background: "#000",
                  border: "1px solid var(--border)",
                  fontSize: 10,
                  maxHeight: 150,
                  overflow: "auto",
                  color: "var(--cyan)",
                }}
              >
                {JSON.stringify(dep?.strategy_state || { status: "idle / awaiting bars" }, null, 2)}
              </pre>
            </div>
          </div>
        </div>
      </div>

      {/* Mode-Specific Workspace */}
      {selectedModeTab === "backtest" ? (
        <div className="panel">
          <div className="panel-head">
            <span>RECENT BACKTESTS FOR {selectedStrategy}</span>
          </div>
          <div className="table-wrap">
            <table className="term-table">
              <thead>
                <tr>
                  <th>RUN NAME</th>
                  <th className="r">RETURN %</th>
                  <th className="r">CAGR %</th>
                  <th className="r">SHARPE</th>
                  <th className="r">MAX DD %</th>
                  <th className="r">WIN RATE</th>
                  <th className="r">TRADES</th>
                </tr>
              </thead>
              <tbody>
                {stratBacktests.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="c muted">NO BACKTESTS SAVED — RUN ONE IN F4 BACKTEST LAB</td>
                  </tr>
                ) : (
                  stratBacktests.map((name) => {
                    const s = backtestSummaries[name];
                    return (
                      <tr key={name}>
                        <td className="amber">{name}</td>
                        <td className={`r ${(s?.total_return_pct ?? 0) >= 0 ? "pos" : "neg"}`}>{fmtPct(s?.total_return_pct)}</td>
                        <td className="r">{fmtPct(s?.cagr_pct)}</td>
                        <td className="r">{fmtNum(s?.sharpe)}</td>
                        <td className="r neg">{fmtNum(s?.max_drawdown_pct)}%</td>
                        <td className="r">{fmtNum(s?.win_rate_pct, 1)}%</td>
                        <td className="r">{s?.n_trades ?? "—"}</td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <>
          {/* Paper / Live Lifecycle & Isolated Config */}
          <div className="grid-2">
            <div className="panel">
              <div className="panel-head">
                <span>{activeExecMode.toUpperCase()} WORKER LIFECYCLE</span>
                <span className={`badge ${dep?.is_running ? "badge-pos" : "badge-muted"}`}>
                  {(dep?.status || "stopped").toUpperCase()}
                </span>
              </div>
              <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {!dep?.is_running ? (
                    <button
                      className={`btn ${activeExecMode === "live" ? "btn-amber" : "btn-pos"}`}
                      onClick={() => controlWorker(selectedStrategy, activeExecMode, "start", activeExecMode === "live")}
                    >
                      <Play size={12} /> START {activeExecMode.toUpperCase()}
                    </button>
                  ) : (
                    <>
                      <button
                        className="btn"
                        onClick={() => controlWorker(selectedStrategy, activeExecMode, dep.is_paused ? "resume" : "pause")}
                      >
                        <Pause size={12} /> {dep.is_paused ? "RESUME" : "PAUSE"}
                      </button>
                      <button
                        className="btn btn-neg"
                        onClick={() => controlWorker(selectedStrategy, activeExecMode, "stop")}
                      >
                        <Square size={12} /> STOP
                      </button>
                      <button
                        className="btn btn-amber"
                        onClick={() => controlWorker(selectedStrategy, activeExecMode, "square-off")}
                      >
                        <Zap size={12} /> SQUARE-OFF
                      </button>
                    </>
                  )}
                  <button
                    className="btn"
                    onClick={() => controlWorker(selectedStrategy, activeExecMode, "reset-kill")}
                  >
                    <RotateCcw size={12} /> RESET KILL
                  </button>
                </div>

                <div className="kpi-strip">
                  <div className="kpi-box">
                    <div className="kpi-label">EQUITY</div>
                    <div className="kpi-val">{fmtINR(dep?.heartbeat?.equity ?? dep?.config.capital)}</div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">DAILY P&amp;L</div>
                    <div className={`kpi-val ${(dep?.heartbeat?.daily_pnl ?? 0) >= 0 ? "pos" : "neg"}`}>
                      {fmtINR(dep?.heartbeat?.daily_pnl ?? 0)}
                    </div>
                  </div>
                  <div className="kpi-box">
                    <div className="kpi-label">KILL SWITCH</div>
                    <div className={`kpi-val ${dep?.heartbeat?.kill_switch ? "neg" : "pos"}`}>
                      {dep?.heartbeat?.kill_switch ? "ENGAGED" : "CLEAR"}
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <div className="panel">
              <div className="panel-head">
                <span>ISOLATED {activeExecMode.toUpperCase()} CONFIG</span>
                <button className="btn btn-amber btn-xs" onClick={saveConfig}>
                  <Save size={11} /> SAVE CONFIG
                </button>
              </div>
              {configDraft && (
                <div className="panel-body" style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6 }}>
                  <label className="mono" style={{ fontSize: 10 }}>
                    CAPITAL
                    <input className="input" style={{ width: "100%" }} value={configDraft.capital} onChange={(e) => setConfigDraft({ ...configDraft, capital: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: 10 }}>
                    ENTRY START
                    <input className="input" style={{ width: "100%" }} value={configDraft.entry_start} onChange={(e) => setConfigDraft({ ...configDraft, entry_start: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: 10 }}>
                    SQUARE OFF
                    <input className="input" style={{ width: "100%" }} value={configDraft.square_off} onChange={(e) => setConfigDraft({ ...configDraft, square_off: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: 10 }}>
                    MAX NOTIONAL
                    <input className="input" style={{ width: "100%" }} value={configDraft.max_notional_per_trade} onChange={(e) => setConfigDraft({ ...configDraft, max_notional_per_trade: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: 10 }}>
                    MAX DAILY LOSS
                    <input className="input" style={{ width: "100%" }} value={configDraft.max_loss_per_day_inr} onChange={(e) => setConfigDraft({ ...configDraft, max_loss_per_day_inr: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: 10 }}>
                    SLIPPAGE (BPS)
                    <input className="input" style={{ width: "100%" }} value={configDraft.slippage_bps} onChange={(e) => setConfigDraft({ ...configDraft, slippage_bps: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: 10, gridColumn: "1 / -1" }}>
                    STRATEGY PARAMS (JSON)
                    <textarea
                      className="textarea"
                      rows={3}
                      style={{ width: "100%" }}
                      value={configDraft.paramsJson}
                      onChange={(e) => setConfigDraft({ ...configDraft, paramsJson: e.target.value })}
                    />
                  </label>
                </div>
              )}
            </div>
          </div>

          {/* Isolated Orders & Trades */}
          <div className="grid-2">
            <div className="panel">
              <div className="panel-head">
                <span>{selectedStrategy} [{activeExecMode.toUpperCase()}] ORDERS</span>
              </div>
              <div className="table-wrap" style={{ maxHeight: 200 }}>
                <table className="term-table">
                  <thead>
                    <tr>
                      <th>TS</th>
                      <th>SYMBOL</th>
                      <th>SIDE</th>
                      <th className="r">QTY</th>
                      <th>STATUS</th>
                      <th>REASON</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stratOrders.length === 0 ? (
                      <tr><td colSpan={6} className="c muted">NO ORDERS</td></tr>
                    ) : (
                      stratOrders.map((o, i) => (
                        <tr key={i}>
                          <td className="muted">{String(o.ts || "").slice(11, 19)}</td>
                          <td>{String(o.symbol || "")}</td>
                          <td className={o.side === "BUY" ? "pos" : "neg"}>{String(o.side || "")}</td>
                          <td className="r">{String(o.quantity || "")}</td>
                          <td><span className={`badge ${o.status === "rejected" ? "badge-neg" : "badge-pos"}`}>{String(o.status || "")}</span></td>
                          <td className="muted">{String(o.reason || "")}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="panel">
              <div className="panel-head">
                <span>{selectedStrategy} [{activeExecMode.toUpperCase()}] TRADES</span>
              </div>
              <div className="table-wrap" style={{ maxHeight: 200 }}>
                <table className="term-table">
                  <thead>
                    <tr>
                      <th>SYMBOL</th>
                      <th>SIDE</th>
                      <th className="r">QTY</th>
                      <th className="r">ENTRY</th>
                      <th className="r">EXIT</th>
                      <th className="r">NET P&amp;L</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stratTrades.length === 0 ? (
                      <tr><td colSpan={6} className="c muted">NO CLOSED TRADES</td></tr>
                    ) : (
                      stratTrades.map((t, i) => (
                        <tr key={i}>
                          <td>{String(t.symbol || "")}</td>
                          <td className={t.side === "BUY" ? "pos" : "neg"}>{String(t.side || "")}</td>
                          <td className="r">{String(t.quantity || "")}</td>
                          <td className="r">{fmtNum(Number(t.entry_price))}</td>
                          <td className="r">{fmtNum(Number(t.exit_price))}</td>
                          <td className={`r ${Number(t.net_pnl) >= 0 ? "pos" : "neg"}`}>{fmtINR(Number(t.net_pnl))}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
