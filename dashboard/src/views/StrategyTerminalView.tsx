import { useEffect, useState } from "react";
import { Play, Pause, Square, Zap, RotateCcw, Save } from "lucide-react";
import { api } from "../api/client";
import { CandlestickChart } from "../components/charts/CandlestickChart";
import { TablePanel } from "../components/terminal/TablePanel";
import { TradesTable } from "../components/terminal/TradesTable";
import { useTerminalStore } from "../store/terminalStore";
import type { BarPoint, StrategyBarsResponse, StrategyMode, StrategyTabMode } from "../types/terminal";
import { fmtAge, fmtINR, fmtNum, fmtPct } from "../utils/format";

const EMPTY_BARS: BarPoint[] = [];
const EMPTY_OVERLAYS: Record<string, { time: string; value: number }[]> = {};

function buildConfigSummary(strategy: string, dep: ReturnType<typeof useTerminalStore.getState>["deployments"][number] | undefined) {
  if (!dep) {
    return { title: strategy, timeframe: "—", rules: ["Configuration not loaded."] };
  }
  const cfg = dep.config;
  const tf = cfg.timeframe === "daily" ? "Daily" : `${cfg.bar_interval_min ?? 5}m`;
  const syms = (cfg.symbols || []).map((s) => s.symbol).join(", ") || "—";
  const paramLines = Object.entries(cfg.params || {}).map(([k, v]) => `${k}: ${String(v)}`);
  return {
    title: `${strategy.toUpperCase()} (${syms})`,
    timeframe: `${tf} · ${cfg.entry_start ?? "—"}–${cfg.entry_end ?? "—"} · Square-off ${cfg.square_off ?? "—"}`,
    rules: [
      `Capital: ${fmtINR(cfg.capital)} · Slippage: ${cfg.slippage_bps ?? "—"} bps`,
      `Risk: Max Notional ${fmtINR(cfg.max_notional_per_trade)} · Max Daily Loss ${fmtINR(cfg.max_loss_per_day_inr)}`,
      ...(paramLines.length ? [`Params: ${paramLines.join(" · ")}`] : []),
    ],
  };
}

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
    setWorkspace,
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
      .catch((err) => {
        setBarsResp(null);
        showToast(err instanceof Error ? err.message : String(err), "err");
      });
  }, [selectedStrategy]);

  useEffect(() => {
    if (!selectedSymbol) return;
    api
      .strategyBars(selectedStrategy, selectedSymbol, undefined, 300)
      .then(setBarsResp)
      .catch((err) => {
        showToast(err instanceof Error ? err.message : String(err), "err");
      });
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

  const rules = buildConfigSummary(selectedStrategy, dep);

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
            {strategies.map((s) => (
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
            <CandlestickChart
              bars={barsResp?.bars ?? EMPTY_BARS}
              overlays={barsResp?.overlays ?? EMPTY_OVERLAYS}
              height={330}
            />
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
                LIVE TELEMETRY ({activeExecMode.toUpperCase()} · HB {fmtAge(dep?.heartbeat?.ts)} · BARS {fmtAge(barsResp?.last_ts)})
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
                {dep?.strategy_state && Object.keys(dep.strategy_state).length > 0
                  ? JSON.stringify(dep.strategy_state, null, 2)
                  : "—"}
              </pre>
            </div>
          </div>
        </div>
      </div>

      {/* Mode-Specific Workspace */}
      {selectedModeTab === "backtest" ? (
        <TablePanel
          title={`RECENT BACKTESTS FOR ${selectedStrategy}`}
          columns={[
            "RUN NAME",
            { label: "RETURN %", align: "r" },
            { label: "CAGR %", align: "r" },
            { label: "SHARPE", align: "r" },
            { label: "MAX DD %", align: "r" },
            { label: "WIN RATE", align: "r" },
            { label: "TRADES", align: "r" },
          ]}
        >
          <tbody>
            {stratBacktests.length === 0 ? (
              <tr>
                <td colSpan={7} className="c muted">NO BACKTESTS SAVED — RUN ONE IN F4 BACKTEST LAB</td>
              </tr>
            ) : (
              stratBacktests.map((name) => {
                const s = backtestSummaries[name];
                return (
                  <tr
                    key={name}
                    style={{ cursor: "pointer" }}
                    title="Open in F4 Backtest Lab"
                    onClick={() => setWorkspace("F4_BACKTEST")}
                  >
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
        </TablePanel>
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
                    <div className={`kpi-val ${dep?.heartbeat?.daily_pnl == null ? "muted" : dep.heartbeat.daily_pnl >= 0 ? "pos" : "neg"}`}>
                      {fmtINR(dep?.heartbeat?.daily_pnl)}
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
            <TablePanel
              title={`${selectedStrategy} [${activeExecMode.toUpperCase()}] ORDERS`}
              maxHeight={200}
              columns={["TS", "SYMBOL", "SIDE", { label: "QTY", align: "r" }, "STATUS", "REASON"]}
            >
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
            </TablePanel>

            <TablePanel title={`${selectedStrategy} [${activeExecMode.toUpperCase()}] TRADES`} maxHeight={200}>
              <TradesTable trades={stratTrades} emptyText="NO CLOSED TRADES" />
            </TablePanel>
          </div>
        </>
      )}
    </div>
  );
}
