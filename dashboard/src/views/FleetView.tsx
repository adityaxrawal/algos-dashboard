import { Play, Pause, Square, Zap, ArrowUpRight } from "lucide-react";
import { useState } from "react";
import { ConfirmLiveModal } from "../components/terminal/ConfirmLiveModal";
import { TablePanel } from "../components/terminal/TablePanel";
import { TradesTable } from "../components/terminal/TradesTable";
import { useTerminalStore } from "../store/terminalStore";
import { fmtAge, fmtINR, fmtNum, fmtPct } from "../utils/format";

export function FleetView() {
  const {
    deployments,
    strategySpecs,
    paperJournal,
    liveJournal,
    positions,
    backtestNames,
    backtestSummaries,
    validations,
    controlWorker,
    setSelectedStrategy,
    setWorkspace,
  } = useTerminalStore();

  const [liveConfirmTarget, setLiveConfirmTarget] = useState<string | null>(null);

  const strategies = Array.from(new Set(deployments.map((d) => d.strategy)));
  const paperCapital = deployments
    .filter((d) => d.mode === "paper")
    .reduce((acc, d) => acc + (d.config.capital || 0), 0);
  const liveCapital = deployments
    .filter((d) => d.mode === "live")
    .reduce((acc, d) => acc + (d.config.capital || 0), 0);

  const openPositions = positions?.positions || [];
  const paperOpen = openPositions.filter((p) => p.mode === "paper").length;
  const liveOpen = openPositions.filter((p) => p.mode === "live").length;

  const findLatestBacktest = (strat: string) => {
    const matches = backtestNames.filter((n) => n.startsWith(strat)).sort();
    const latest = matches[matches.length - 1];
    return latest ? { name: latest, summary: backtestSummaries[latest] } : null;
  };

  const findValidation = (strat: string) =>
    validations.find((v) => v.name.includes(strat));

  return (
    <div className="view-fleet">
      {/* Top KPI Strip */}
      <div className="kpi-strip">
        <div className="kpi-box">
          <div className="kpi-label">PAPER CAPITAL / P&amp;L</div>
          <div className={`kpi-val ${paperJournal?.kpis.net_pnl == null ? "muted" : paperJournal.kpis.net_pnl >= 0 ? "pos" : "neg"}`}>
            {fmtINR(paperJournal?.kpis.net_pnl)}
          </div>
          <div className="kpi-sub">
            ALLOC {fmtINR(paperCapital)} · {paperJournal?.kpis.n_trades ?? "—"} TRADES
          </div>
        </div>

        <div className="kpi-box">
          <div className="kpi-label">LIVE CAPITAL / P&amp;L</div>
          <div className={`kpi-val ${liveJournal?.kpis.net_pnl == null ? "muted" : liveJournal.kpis.net_pnl >= 0 ? "pos" : "neg"}`}>
            {fmtINR(liveJournal?.kpis.net_pnl)}
          </div>
          <div className="kpi-sub">
            ALLOC {fmtINR(liveCapital)} · {liveJournal?.kpis.n_trades ?? "—"} TRADES
          </div>
        </div>

        <div className="kpi-box">
          <div className="kpi-label">OPEN POSITIONS</div>
          <div className="kpi-val cyan">{openPositions.length}</div>
          <div className="kpi-sub">
            PAPER: {paperOpen} · LIVE: {liveOpen}
          </div>
        </div>

        <div className="kpi-box">
          <div className="kpi-label">PAPER WIN RATE</div>
          <div className="kpi-val">{fmtNum(paperJournal?.kpis.win_rate_pct, 1)}%</div>
          <div className="kpi-sub">COSTS {fmtINR(paperJournal?.kpis.total_costs)}</div>
        </div>

        <div className="kpi-box">
          <div className="kpi-label">ACTIVE WORKERS</div>
          <div className="kpi-val amber">
            {deployments.filter((d) => d.is_running).length} / {deployments.length}
          </div>
          <div className="kpi-sub">
            HALTED: {deployments.filter((d) => d.status === "halted").length}
          </div>
        </div>
      </div>

      {/* Multi-Strategy Command Matrix */}
      <div className="panel">
        <div className="panel-head">
          <span>FLEET COMMAND MATRIX — BACKTEST vs PAPER vs LIVE</span>
          <span className="muted hide-sm">ISOLATED WORKERS PER (STRATEGY, MODE)</span>
        </div>
        <div className="table-wrap">
          <table className="term-table">
            <thead>
              <tr>
                <th>STRATEGY</th>
                <th>TF / VEHICLE</th>
                <th>LATEST BACKTEST</th>
                <th>VALID</th>
                <th>PAPER DEPLOYMENT</th>
                <th className="r">PAPER P&amp;L / POS</th>
                <th>PAPER CTRL</th>
                <th>LIVE DEPLOYMENT</th>
                <th className="r">LIVE P&amp;L / POS</th>
                <th>LIVE CTRL</th>
              </tr>
            </thead>
            <tbody>
              {strategies.map((strat) => {
                const paper = deployments.find((d) => d.strategy === strat && d.mode === "paper");
                const live = deployments.find((d) => d.strategy === strat && d.mode === "live");
                const spec = strategySpecs[strat];
                // Vehicle is real data: the configured tradingsymbols, else the spec's supported instrument types.
                const cfgSymbols = (paper ?? live)?.config.symbols || [];
                const meta = {
                  label: spec?.name ?? strat,
                  vehicle: cfgSymbols.length
                    ? cfgSymbols.map((s) => `${s.symbol} ${s.instrument ?? ""}`.trim()).join(", ")
                    : spec
                      ? spec.supported_instruments.join("/")
                      : "—",
                };
                const bt = findLatestBacktest(strat);
                const val = findValidation(strat);

                const statusBadge = (status?: string) => {
                  if (status === "running") return "badge-pos";
                  if (status === "paused") return "badge-cyan";
                  if (status === "halted") return "badge-neg";
                  return "badge-muted";
                };

                const valBadge =
                  val?.verdict === "PASS"
                    ? "badge-pos"
                    : val?.verdict === "WARN"
                    ? "badge-live"
                    : val?.verdict === "FAIL"
                    ? "badge-neg"
                    : "badge-muted";

                const pPosCount = Object.keys(paper?.heartbeat?.positions || {}).length;
                const lPosCount = Object.keys(live?.heartbeat?.positions || {}).length;

                return (
                  <tr key={strat}>
                    <td>
                      <button
                        className="btn btn-xs"
                        style={{ border: "none", padding: 0, background: "transparent", color: "var(--amber)" }}
                        onClick={() => {
                          setSelectedStrategy(strat, "paper");
                          setWorkspace("F2_STRATEGY");
                        }}
                      >
                        {strat} <ArrowUpRight size={11} />
                      </button>
                      <div className="muted" style={{ fontSize: "var(--fs-micro)" }}>{meta.label}</div>
                    </td>
                    <td>
                      <span className="cyan">{paper?.timeframe || "—"}</span>
                      <div className="muted" style={{ fontSize: "var(--fs-micro)" }}>{meta.vehicle}</div>
                    </td>
                    <td>
                      {bt?.summary ? (
                        <div>
                          <span className={(bt.summary.total_return_pct ?? 0) >= 0 ? "pos" : "neg"}>
                            {fmtPct(bt.summary.total_return_pct)}
                          </span>{" "}
                          <span className="muted">SR {fmtNum(bt.summary.sharpe, 2)}</span>
                          <div className="muted" style={{ fontSize: "var(--fs-micro)" }}>
                            DD {fmtNum(bt.summary.max_drawdown_pct, 1)}% · {bt.summary.n_trades ?? 0}T
                          </div>
                        </div>
                      ) : (
                        <span className="muted">NO RUN</span>
                      )}
                    </td>
                    <td>
                      <span className={`badge ${valBadge}`}>{val?.verdict || "—"}</span>
                    </td>

                    {/* PAPER */}
                    <td>
                      <span className={`badge ${statusBadge(paper?.status)}`}>
                        {(paper?.status || "stopped").toUpperCase()}
                      </span>
                      <div className="muted" style={{ fontSize: "var(--fs-micro)" }}>
                        HB {fmtAge(paper?.heartbeat?.ts)}
                      </div>
                    </td>
                    <td className="r">
                      <span className={paper?.heartbeat?.daily_pnl == null ? "muted" : paper.heartbeat.daily_pnl >= 0 ? "pos" : "neg"}>
                        {fmtINR(paper?.heartbeat?.daily_pnl)}
                      </span>
                      <div className="muted" style={{ fontSize: "var(--fs-micro)" }}>{pPosCount} POS</div>
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: 3 }}>
                        {!paper?.is_running ? (
                          <button
                            className="btn btn-pos btn-xs"
                            title="Start Paper"
                            onClick={() => controlWorker(strat, "paper", "start")}
                          >
                            <Play size={10} />
                          </button>
                        ) : (
                          <>
                            <button
                              className="btn btn-xs"
                              title={paper.is_paused ? "Resume" : "Pause"}
                              onClick={() => controlWorker(strat, "paper", paper.is_paused ? "resume" : "pause")}
                            >
                              <Pause size={10} />
                            </button>
                            <button
                              className="btn btn-neg btn-xs"
                              title="Stop Paper"
                              onClick={() => controlWorker(strat, "paper", "stop")}
                            >
                              <Square size={10} />
                            </button>
                            <button
                              className="btn btn-amber btn-xs"
                              title="Square-Off Paper"
                              onClick={() => controlWorker(strat, "paper", "square-off")}
                            >
                              <Zap size={10} />
                            </button>
                          </>
                        )}
                      </div>
                    </td>

                    {/* LIVE */}
                    <td>
                      <span className={`badge ${statusBadge(live?.status)}`}>
                        {(live?.status || "stopped").toUpperCase()}
                      </span>
                      <div className="muted" style={{ fontSize: "var(--fs-micro)" }}>
                        HB {fmtAge(live?.heartbeat?.ts)}
                      </div>
                    </td>
                    <td className="r">
                      <span className={live?.heartbeat?.daily_pnl == null ? "muted" : live.heartbeat.daily_pnl >= 0 ? "pos" : "neg"}>
                        {fmtINR(live?.heartbeat?.daily_pnl)}
                      </span>
                      <div className="muted" style={{ fontSize: "var(--fs-micro)" }}>{lPosCount} POS</div>
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: 3 }}>
                        {!live?.is_running ? (
                          <button
                            className="btn btn-amber btn-xs"
                            title="Deploy Live"
                            onClick={() => setLiveConfirmTarget(strat)}
                          >
                            <Play size={10} /> LIVE
                          </button>
                        ) : (
                          <>
                            <button
                              className="btn btn-xs"
                              title={live.is_paused ? "Resume" : "Pause"}
                              onClick={() => controlWorker(strat, "live", live.is_paused ? "resume" : "pause")}
                            >
                              <Pause size={10} />
                            </button>
                            <button
                              className="btn btn-neg btn-xs"
                              title="Stop Live"
                              onClick={() => controlWorker(strat, "live", "stop")}
                            >
                              <Square size={10} />
                            </button>
                            <button
                              className="btn btn-amber btn-xs"
                              title="Square-Off Live"
                              onClick={() => controlWorker(strat, "live", "square-off")}
                            >
                              <Zap size={10} />
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Bottom Split: Open Positions + Recent Rejections */}
      <div className="grid-2">
        <TablePanel
          title="ACTIVE OPEN POSITIONS (PAPER &amp; LIVE)"
          headerRight={<span className="muted">{openPositions.length} OPEN</span>}
          columns={[
            "STRAT",
            "MODE",
            "SYMBOL",
            { label: "QTY", align: "r" },
            { label: "AVG", align: "r" },
            { label: "LTP", align: "r" },
            { label: "STOP", align: "r" },
            { label: "UPNL", align: "r" },
          ]}
        >
          <tbody>
            {openPositions.length === 0 ? (
              <tr>
                <td colSpan={8} className="c muted">NO OPEN POSITIONS</td>
              </tr>
            ) : (
              openPositions.map((p, i) => (
                <tr key={`${p.strategy}-${p.mode}-${p.symbol}-${i}`}>
                  <td className="amber">{p.strategy}</td>
                  <td>
                    <span className={`badge ${p.mode === "live" ? "badge-live" : "badge-paper"}`}>
                      {p.mode}
                    </span>
                  </td>
                  <td>{p.symbol}</td>
                  <td className={`r ${p.quantity > 0 ? "pos" : "neg"}`}>{p.quantity}</td>
                  <td className="r">{fmtNum(p.avg_price)}</td>
                  <td className="r">{fmtNum(p.ltp)}</td>
                  <td className="r muted">{p.stop ? fmtNum(p.stop) : "—"}</td>
                  <td className={`r ${(p.unrealized_pnl ?? 0) >= 0 ? "pos" : "neg"}`}>
                    {fmtINR(p.unrealized_pnl)}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </TablePanel>

        <TablePanel
          title="RECENT JOURNAL TRADES (PAPER + LIVE)"
          headerRight={<span className="muted">LATEST 10</span>}
        >
          <TradesTable
            trades={[...(paperJournal?.trades || []), ...(liveJournal?.trades || [])].slice(-10).reverse()}
            showStrategyMode
          />
        </TablePanel>
      </div>

      {/* Live Deploy Confirmation Modal */}
      {liveConfirmTarget && (
        <ConfirmLiveModal
          strategy={liveConfirmTarget}
          onCancel={() => setLiveConfirmTarget(null)}
          onConfirm={async (txt) => {
            const target = liveConfirmTarget;
            setLiveConfirmTarget(null);
            await controlWorker(target, "live", "start", true, txt);
          }}
        />
      )}
    </div>
  );
}
