import { useEffect, useState } from "react";
import { Play, Pause, Square, Zap, RotateCcw, Save } from "lucide-react";
import { api, formatError } from "../api/client";
import { CandlestickChart } from "../components/charts/CandlestickChart";
import { ConfirmLiveModal } from "../components/terminal/ConfirmLiveModal";
import { InstrumentSelector } from "../components/terminal/InstrumentSelector";
import { TablePanel } from "../components/terminal/TablePanel";
import { TradesTable } from "../components/terminal/TradesTable";
import { useTrackedJob } from "../hooks/useTrackedJob";
import { useTerminalStore } from "../store/terminalStore";
import type { BarPoint, PromotionResultDTO, StrategyBarsResponse, StrategyMode, StrategyTabMode, SymbolSpec } from "../types/terminal";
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
      `Risk: Max Daily Loss ${fmtINR(cfg.max_loss_per_day_inr)}`,
      ...(paramLines.length ? [`Params: ${paramLines.join(" · ")}`] : []),
    ],
  };
}

export function StrategyTerminalView() {
  const {
    deployments,
    strategySpecs,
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
  const [liveConfirmOpen, setLiveConfirmOpen] = useState(false);
  const [promotion, setPromotion] = useState<PromotionResultDTO | null>(null);
  const [configDraft, setConfigDraft] = useState<{
    capital: string;
    entry_start: string;
    entry_end: string;
    square_off: string;
    max_loss_per_day_inr: string;
    slippage_bps: string;
    symbols: SymbolSpec[];
    paramsJson: string;
  } | null>(null);
  const [paramsError, setParamsError] = useState<string | null>(null);
  const { submitJob } = useTrackedJob();

  // Validate the params textarea as JSON; returns the parsed object or null.
  const parseParams = (raw: string): Record<string, unknown> | null => {
    try {
      const parsed = JSON.parse(raw || "{}");
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        setParamsError("Params must be a JSON object");
        return null;
      }
      setParamsError(null);
      return parsed as Record<string, unknown>;
    } catch (err) {
      setParamsError(err instanceof Error ? err.message : "Invalid JSON");
      return null;
    }
  };

  // Numeric config fields must parse as finite numbers before save.
  const numericFieldError = (() => {
    if (!configDraft) return null;
    for (const key of [
      "capital",
      "max_loss_per_day_inr",
      "slippage_bps",
    ] as const) {
      const v = Number(configDraft[key]);
      if (!Number.isFinite(v)) return `${key.replace(/_/g, " ")} must be a number`;
    }
    if (!configDraft.entry_start.trim()) return "entry start is required";
    if (!configDraft.entry_end.trim()) return "entry end is required";
    if (!configDraft.square_off.trim()) return "square off is required";
    return null;
  })();

  const saveBlocked = !configDraft || paramsError !== null || numericFieldError !== null;

  const strategies = Array.from(new Set(deployments.map((d) => d.strategy)));
  const activeExecMode: StrategyMode = selectedModeTab === "live" ? "live" : "paper";
  const dep = deployments.find(
    (d) => d.strategy === selectedStrategy && d.mode === activeExecMode
  );
  const spec = strategySpecs[selectedStrategy];
  const depSymbolsKey = (dep?.config.symbols || []).map((s) => `${s.symbol}:${s.segment}:${s.instrument}`).join(",");
  const hasOpenPositions = Boolean(dep?.heartbeat?.positions && Object.keys(dep.heartbeat.positions).length > 0);
  const symbolsLocked = Boolean(dep?.is_running || hasOpenPositions);
  const symbolsLockReason = dep?.is_running ? "STOP WORKER TO EDIT" : hasOpenPositions ? "CLOSE POSITIONS TO EDIT" : undefined;

  useEffect(() => {
    setSelectedSymbol("");
    setPromotion(null);
    api
      .strategyBars(selectedStrategy, undefined, undefined, 300, activeExecMode)
      .then((res) => {
        setBarsResp(res);
        if (res.symbol) setSelectedSymbol(res.symbol);
      })
      .catch((err) => {
        setBarsResp(null);
        showToast(formatError(err), "err");
      });
    // Paper→live promotion readiness (GET /api/ops/promotion/{strategy}) — read-only.
    api
      .opsPromotion(selectedStrategy)
      .then(setPromotion)
      .catch(() => setPromotion(null));
  }, [selectedStrategy, activeExecMode, depSymbolsKey]);

  useEffect(() => {
    if (!selectedSymbol) return;
    api
      .strategyBars(selectedStrategy, selectedSymbol, undefined, 300, activeExecMode)
      .then(setBarsResp)
      .catch((err) => {
        showToast(formatError(err), "err");
      });
  }, [selectedSymbol, selectedStrategy, activeExecMode]);

  useEffect(() => {
    if (!dep) return;
    setConfigDraft({
      capital: String(dep.config.capital ?? 1000000),
      entry_start: dep.config.entry_start ?? "09:20",
      entry_end: dep.config.entry_end ?? "14:30",
      square_off: dep.config.square_off ?? "15:00",
      max_loss_per_day_inr: String(dep.config.max_loss_per_day_inr ?? 30000),
      slippage_bps: String(dep.config.slippage_bps ?? 5),
      symbols: dep.config.symbols || [],
      paramsJson: JSON.stringify(dep.config.params || {}, null, 2),
    });
  }, [dep?.strategy, dep?.mode, depSymbolsKey]);

  const rules = buildConfigSummary(selectedStrategy, dep);

  const journal = activeExecMode === "live" ? liveJournal : paperJournal;
  const stratOrders = (journal?.orders || []).filter((o) => o.strategy === selectedStrategy).slice(-30).reverse();
  const stratTrades = (journal?.trades || []).filter((t) => t.strategy === selectedStrategy).slice(-30).reverse();
  const stratBacktests = backtestNames.filter((n) => n.startsWith(selectedStrategy)).slice(-5).reverse();

  const saveConfig = async () => {
    if (!configDraft || saveBlocked) return;
    const parsedParams = parseParams(configDraft.paramsJson);
    if (!parsedParams) return;
    try {
      await api.updateDeploymentConfig(selectedStrategy, activeExecMode, {
        capital: Number(configDraft.capital),
        entry_start: configDraft.entry_start,
        entry_end: configDraft.entry_end,
        square_off: configDraft.square_off,
        max_loss_per_day_inr: Number(configDraft.max_loss_per_day_inr),
        slippage_bps: Number(configDraft.slippage_bps),
        ...(!symbolsLocked ? { symbols: configDraft.symbols } : {}),
        params: parsedParams,
      });
      showToast(`Saved ${selectedStrategy} (${activeExecMode}) config`, "ok");
      await refreshCore();
    } catch (err) {
      showToast(formatError(err), "err");
    }
  };

  return (
    <div className="view-strategy">
      {/* Strategy & Mode Header */}
      <div className="panel">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 6, padding: "4px 8px", borderBottom: "1px solid var(--border)" }}>
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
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
          <div className="mono muted" style={{ fontSize: "var(--fs-chrome)" }}>{rules.timeframe}</div>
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

      {/* Chart (left) + live telemetry (right, full height) */}
      <div className="view-strategy-body">
          <div className="panel ss-chart">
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
            <div className="panel-body chart-fill" style={{ padding: 0 }}>
              <CandlestickChart
                bars={barsResp?.bars ?? EMPTY_BARS}
                overlays={barsResp?.overlays ?? EMPTY_OVERLAYS}
              />
            </div>
          </div>

        {/* How It Works & Live Signal State Machine (right column, full height) */}
        <div className="panel ss-tele">
          <div className="panel-head">
            <span>HOW IT WORKS &amp; LIVE SIGNAL STATE</span>
            <span className={`badge ${activeExecMode === "live" ? "badge-live" : "badge-paper"}`}>
              {selectedModeTab.toUpperCase()}
            </span>
          </div>
          <div className="panel-body tile-col" style={{ display: "flex", flexDirection: "column", gap: 8, overflow: "auto" }}>
            <div className="mono amber" style={{ fontWeight: 700 }}>{rules.title}</div>
            <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
              {rules.rules.map((r, i) => (
                <div key={i} className="mono" style={{ fontSize: "var(--fs-chrome)", color: "var(--text-primary)" }}>{r}</div>
              ))}
            </div>

            <div style={{ borderTop: "1px solid var(--border)", paddingTop: 6, display: "flex", flexDirection: "column", flex: "1 0 90px", minHeight: 90 }}>
              <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginBottom: 4 }}>
                LIVE TELEMETRY ({activeExecMode.toUpperCase()} · HB {fmtAge(dep?.heartbeat?.ts)} · BARS {fmtAge(barsResp?.last_ts)})
              </div>
              <pre
                className="mono"
                style={{
                  margin: 0,
                  padding: 6,
                  background: "var(--bg-canvas)",
                  border: "1px solid var(--border)",
                  fontSize: "var(--fs-micro)",
                  flex: 1,
                  minHeight: 0,
                  overflow: "auto",
                  color: "var(--cyan)",
                }}
              >
                {dep?.strategy_state && Object.keys(dep.strategy_state).length > 0
                  ? JSON.stringify(dep.strategy_state, null, 2)
                  : "—"}
              </pre>
            </div>

            {/* Strategy spec (GET /api/strategies/specs) — hypothesis + parameter ranges */}
            {spec && (
              <div style={{ borderTop: "1px solid var(--border)", paddingTop: 6 }}>
                <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginBottom: 4 }}>
                  STRATEGY SPEC · {spec.timeframe.toUpperCase()} · WARMUP {spec.warmup_bars} BARS ·{" "}
                  {spec.allows_overnight ? "OVERNIGHT OK" : "NO OVERNIGHT"}
                </div>
                <div className="mono" style={{ fontSize: "var(--fs-micro)", color: "var(--text-muted)", marginBottom: 6 }}>
                  {spec.hypothesis}
                </div>
                <div className="table-wrap" style={{ flex: "0 0 auto" }}>
                  <table className="term-table">
                    <thead>
                      <tr>
                        <th>PARAM</th>
                        <th className="r">DEFAULT</th>
                        <th className="r">MIN</th>
                        <th className="r">MAX</th>
                        <th style={{ minWidth: 180 }}>DESCRIPTION</th>
                      </tr>
                    </thead>
                    <tbody>
                      {spec.params.map((p) => (
                        <tr key={p.name}>
                          <td className="amber">{p.name}</td>
                          <td className="r">{String(p.default)}</td>
                          <td className="r muted">{String(p.min_val)}</td>
                          <td className="r muted">{String(p.max_val)}</td>
                          <td className="muted wrap-cell" style={{ minWidth: 180 }}>{p.description}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        </div>

      {/* Mode-Specific Workspace (left column, under the chart) */}
      {selectedModeTab === "backtest" ? (
        <div className="ss-bottom">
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
        </div>
      ) : (
        <>
          {/* Paper / Live Lifecycle & Isolated Config (mid band) */}
          <div className="ss-mid">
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
                      onClick={() => {
                        if (activeExecMode === "live") {
                          // Same typed-"LIVE" gate as the Fleet matrix.
                          setLiveConfirmOpen(true);
                        } else {
                          void controlWorker(selectedStrategy, activeExecMode, "start");
                        }
                      }}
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

                {/* Paper→live promotion gate (GET /api/ops/promotion/{strategy}) */}
                <div style={{ borderTop: "1px solid var(--border)", paddingTop: 6 }}>
                  <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginBottom: 4 }}>
                    PAPER → LIVE PROMOTION GATE
                  </div>
                  {!promotion ? (
                    <div className="mono muted">—</div>
                  ) : (
                    <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                        <span className={`badge ${promotion.passed ? "badge-pos" : "badge-neg"}`}>
                          {promotion.passed ? "PASSED" : "NOT READY"}
                        </span>
                        <span className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                          SESSIONS {promotion.sessions} · TRADES {promotion.n_trades} · PAPER EXP{" "}
                          {fmtINR(promotion.paper_expectancy_inr)} · BT EXP{" "}
                          {fmtINR(promotion.backtest_expectancy_inr)} · DIVERGENCE{" "}
                          {promotion.divergence_pct == null ? "—" : `${promotion.divergence_pct.toFixed(1)}%`}
                        </span>
                      </div>
                      {promotion.reasons.length > 0 && (
                        <div style={{ display: "flex", flexDirection: "column", gap: 1 }}>
                          {promotion.reasons.map((r, i) => (
                            <div key={i} className="mono" style={{ fontSize: "var(--fs-micro)", color: "var(--text-muted)" }}>
                              · {r}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </div>

            <div className="panel">
              <div className="panel-head">
                <span>ISOLATED {activeExecMode.toUpperCase()} CONFIG</span>
                <button className="btn btn-amber btn-xs" disabled={saveBlocked} onClick={saveConfig}>
                  <Save size={11} /> SAVE CONFIG
                </button>
              </div>
              {configDraft && (
                <div className="panel-body config-form-grid">
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    CAPITAL
                    <input className="input" style={{ display: "block", width: "100%" }} value={configDraft.capital} onChange={(e) => setConfigDraft({ ...configDraft, capital: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    ENTRY START
                    <input className="input" style={{ display: "block", width: "100%" }} value={configDraft.entry_start} onChange={(e) => setConfigDraft({ ...configDraft, entry_start: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    ENTRY END
                    <input className="input" style={{ display: "block", width: "100%" }} value={configDraft.entry_end} onChange={(e) => setConfigDraft({ ...configDraft, entry_end: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    SQUARE OFF
                    <input className="input" style={{ display: "block", width: "100%" }} value={configDraft.square_off} onChange={(e) => setConfigDraft({ ...configDraft, square_off: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    MAX DAILY LOSS
                    <input className="input" style={{ display: "block", width: "100%" }} value={configDraft.max_loss_per_day_inr} onChange={(e) => setConfigDraft({ ...configDraft, max_loss_per_day_inr: e.target.value })} />
                  </label>
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    SLIPPAGE (BPS)
                    <input className="input" style={{ display: "block", width: "100%" }} value={configDraft.slippage_bps} onChange={(e) => setConfigDraft({ ...configDraft, slippage_bps: e.target.value })} />
                  </label>
                  <div style={{ gridColumn: "1 / -1", borderTop: "1px solid var(--border)", paddingTop: 6 }}>
                    <InstrumentSelector
                      strategy={selectedStrategy}
                      spec={spec}
                      value={configDraft.symbols}
                      onChange={(symbols) => setConfigDraft({ ...configDraft, symbols })}
                      disabled={symbolsLocked}
                      disabledReason={symbolsLockReason}
                      onRefreshMaster={(seg) =>
                        void submitJob(() => api.submitInstrumentsRefresh(seg), `Instrument master refresh (${seg}) queued: {id}`)
                      }
                    />
                  </div>
                  <label className="mono" style={{ fontSize: "var(--fs-micro)", gridColumn: "1 / -1" }}>
                    STRATEGY PARAMS (JSON)
                    <textarea
                      className="textarea"
                      rows={2}
                      style={{ display: "block", width: "100%", minHeight: 52 }}
                      value={configDraft.paramsJson}
                      onChange={(e) => {
                        setConfigDraft({ ...configDraft, paramsJson: e.target.value });
                        parseParams(e.target.value);
                      }}
                    />
                  </label>
                  {(paramsError || numericFieldError) && (
                    <div className="mono neg" style={{ gridColumn: "1 / -1", fontSize: "var(--fs-micro)" }}>
                      {paramsError ?? numericFieldError}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Isolated Orders & Trades (fill remaining height) */}
          <div className="ss-bottom">
            <TablePanel
              title={`${selectedStrategy} [${activeExecMode.toUpperCase()}] ORDERS`}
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

            <TablePanel title={`${selectedStrategy} [${activeExecMode.toUpperCase()}] TRADES`}>
              <TradesTable trades={stratTrades} showTs showReason emptyText="NO CLOSED TRADES" />
            </TablePanel>
          </div>
        </>
      )}
      </div>

      {liveConfirmOpen && (
        <ConfirmLiveModal
          strategy={selectedStrategy}
          onCancel={() => setLiveConfirmOpen(false)}
          onConfirm={async (txt) => {
            setLiveConfirmOpen(false);
            await controlWorker(selectedStrategy, "live", "start", true, txt);
          }}
        />
      )}
    </div>
  );
}
