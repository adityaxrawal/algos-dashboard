import { useEffect, useState } from "react";
import { Pause, RefreshCw, RotateCcw, Square, Zap } from "lucide-react";
import { api } from "../api/client";
import { useTerminalStore } from "../store/terminalStore";
import type { DhanAccountSnapshot } from "../types/terminal";
import { fmtAge, fmtINR, fmtNum } from "../utils/format";

export function BlotterRiskView() {
  const { deployments, positions, paperJournal, liveJournal, controlWorker, refreshCore, showToast } = useTerminalStore();
  const [account, setAccount] = useState<DhanAccountSnapshot | null>(null);
  const [modeFilter, setModeFilter] = useState<"all" | "paper" | "live">("all");
  const [tab, setTab] = useState<"orders" | "fills" | "trades">("orders");
  // Inline max-loss limit editor: `${strategy}:${mode}` -> draft string
  const [limitDrafts, setLimitDrafts] = useState<Record<string, string>>({});

  const saveLimit = async (strategy: string, mode: "paper" | "live", raw: string) => {
    const v = Number(raw);
    if (!Number.isFinite(v)) return;
    try {
      await api.updateDeploymentConfig(strategy, mode, { max_loss_per_day_inr: v });
      showToast(`Updated ${strategy} (${mode}) max daily loss`, "ok");
      setLimitDrafts((d) => {
        const next = { ...d };
        delete next[`${strategy}:${mode}`];
        return next;
      });
      await refreshCore();
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  const loadAccount = () => {
    api.dhanAccount().then(setAccount).catch((err) => {
      showToast(err instanceof Error ? err.message : String(err), "err");
    });
  };

  useEffect(() => {
    loadAccount();
    // Keep broker funds/positions/holdings/orders fresh alongside refreshCore.
    const id = window.setInterval(loadAccount, 15000);
    return () => window.clearInterval(id);
  }, []);

  const rows = (() => {
    const p = paperJournal?.[tab] || [];
    const l = liveJournal?.[tab] || [];
    const combined = modeFilter === "paper" ? p : modeFilter === "live" ? l : [...p, ...l];
    return combined.slice(-150).reverse();
  })();

  const funds = account?.funds || {};

  return (
    <div className="view-blotter">
      {/* Dhan Account & Risk Circuit Breakers */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-head">
            <span>DHAN LIVE ACCOUNT &amp; MARGIN</span>
            <button className="btn btn-xs" onClick={loadAccount}>
              <RefreshCw size={10} /> SYNC DHAN
            </button>
          </div>
          <div className="panel-body">
            {!account?.connected ? (
              <div className="mono muted">{account?.error || "Dhan account not connected"}</div>
            ) : (
              <div className="kpi-strip">
                <div className="kpi-box">
                  <div className="kpi-label">AVAIL BALANCE</div>
                  <div className="kpi-val pos">
                    {fmtINR(
                      (funds.availabelBalance ?? funds.availableBalance) != null
                        ? Number(funds.availabelBalance ?? funds.availableBalance)
                        : null,
                    )}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">UTILIZED</div>
                  <div className="kpi-val amber">
                    {fmtINR(funds.utilizedAmount != null ? Number(funds.utilizedAmount) : null)}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">SOD LIMIT</div>
                  <div className="kpi-val cyan">
                    {fmtINR(funds.sodLimit != null ? Number(funds.sodLimit) : null)}
                  </div>
                </div>
                <div className="kpi-box">
                  <div className="kpi-label">BROKER POS / HOLD</div>
                  <div className="kpi-val">{account.positions.length} / {account.holdings.length}</div>
                </div>
              </div>
            )}

            {/* GET /api/dhan/account → orders[] — raw broker order list */}
            {account?.connected && (
              <div style={{ marginTop: 8 }}>
                <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginBottom: 4 }}>
                  BROKER ORDERS ({account.orders.length})
                </div>
                <div className="table-wrap">
                  <table className="term-table">
                    <thead>
                      <tr>
                        <th>ORDER ID</th>
                        <th>SYMBOL</th>
                        <th>SIDE</th>
                        <th className="r">QTY</th>
                        <th className="r">PRICE</th>
                        <th>STATUS</th>
                      </tr>
                    </thead>
                    <tbody>
                      {account.orders.length === 0 ? (
                        <tr><td colSpan={6} className="c muted">NO BROKER ORDERS</td></tr>
                      ) : (
                        account.orders.map((o, i) => {
                          const rec = o as Record<string, unknown>;
                          return (
                            <tr key={i}>
                              <td className="muted">{String(rec.orderId ?? rec.order_id ?? "—")}</td>
                              <td>{String(rec.tradingSymbol ?? rec.symbol ?? "—")}</td>
                              <td className={String(rec.transactionType ?? rec.side) === "BUY" ? "pos" : "neg"}>
                                {String(rec.transactionType ?? rec.side ?? "—")}
                              </td>
                              <td className="r">{String(rec.quantity ?? rec.qty ?? "—")}</td>
                              <td className="r">{String(rec.price ?? rec.orderPrice ?? "—")}</td>
                              <td>
                                <span className={`badge ${String(rec.orderStatus ?? rec.status) === "PENDING" ? "badge-live" : "badge-muted"}`}>
                                  {String(rec.orderStatus ?? rec.status ?? "—")}
                                </span>
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <span>RISK CIRCUIT BREAKERS (DAILY LOSS UTILIZATION)</span>
          </div>
          <div className="table-wrap">
            <table className="term-table">
              <thead>
                <tr>
                  <th>WORKER</th>
                  <th className="r">DAILY P&amp;L</th>
                  <th className="r">MAX LOSS LIMIT</th>
                  <th>KILL SWITCH</th>
                  <th>CTRL</th>
                </tr>
              </thead>
              <tbody>
                {deployments.map((d) => {
                  const pnl = d.heartbeat?.daily_pnl;
                  const limit = d.config.max_loss_per_day_inr;
                  const key = `${d.strategy}:${d.mode}`;
                  return (
                    <tr key={key}>
                      <td>
                        <span className="amber">{d.strategy}</span>{" "}
                        <span className={`badge ${d.mode === "live" ? "badge-live" : "badge-paper"}`}>{d.mode}</span>
                      </td>
                      <td className={`r ${pnl == null ? "muted" : pnl >= 0 ? "pos" : "neg"}`}>{fmtINR(pnl)}</td>
                      <td className="r">
                        <input
                          className="input"
                          style={{ width: 100, textAlign: "right" }}
                          value={limitDrafts[key] ?? (limit == null ? "" : String(limit))}
                          onChange={(e) => setLimitDrafts({ ...limitDrafts, [key]: e.target.value })}
                          onBlur={(e) => {
                            const raw = e.target.value;
                            if (raw !== "" && Number(raw) !== limit) void saveLimit(d.strategy, d.mode, raw);
                          }}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                          }}
                          title="max_loss_per_day_inr (saved on blur / Enter)"
                        />
                      </td>
                      <td>
                        <span className={`badge ${d.heartbeat?.kill_switch ? "badge-neg" : "badge-pos"}`}>
                          {d.heartbeat?.kill_switch ? "HALTED" : "ARMED"}
                        </span>
                      </td>
                      <td>
                        <div style={{ display: "flex", gap: 3 }}>
                          {d.is_running ? (
                            <button
                              className="btn btn-xs"
                              title={d.is_paused ? "Resume" : "Pause"}
                              onClick={() => void controlWorker(d.strategy, d.mode, d.is_paused ? "resume" : "pause")}
                            >
                              <Pause size={10} /> {d.is_paused ? "RES" : "PAU"}
                            </button>
                          ) : null}
                          <button
                            className="btn btn-xs btn-neg"
                            title="Stop worker"
                            onClick={() => void controlWorker(d.strategy, d.mode, "stop")}
                          >
                            <Square size={10} />
                          </button>
                          <button
                            className="btn btn-xs btn-amber"
                            title="Square off INTRADAY positions"
                            onClick={() => void controlWorker(d.strategy, d.mode, "square-off")}
                          >
                            <Zap size={10} />
                          </button>
                          <button
                            className="btn btn-xs"
                            title="Reset kill switch"
                            onClick={() => void controlWorker(d.strategy, d.mode, "reset-kill")}
                          >
                            <RotateCcw size={10} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* GET /api/positions → heartbeats[] — per-worker cash / equity / pending */}
          <div style={{ borderTop: "1px solid var(--border)", padding: "6px 8px", minHeight: 0, display: "flex", flexDirection: "column" }}>
            <div className="mono muted" style={{ fontSize: "var(--fs-micro)", marginBottom: 4 }}>
              WORKER HEARTBEATS ({positions?.heartbeats?.length ?? 0})
            </div>
            <div className="table-wrap">
              <table className="term-table">
                <thead>
                  <tr>
                    <th>WORKER</th>
                    <th>STATUS</th>
                    <th className="r">PID</th>
                    <th className="r">CASH</th>
                    <th className="r">EQUITY</th>
                    <th className="r">PENDING</th>
                    <th>LAST HB</th>
                  </tr>
                </thead>
                <tbody>
                  {(positions?.heartbeats?.length ?? 0) === 0 ? (
                    <tr><td colSpan={7} className="c muted">NO WORKER HEARTBEATS</td></tr>
                  ) : (
                    (positions?.heartbeats ?? []).map((h, i) => (
                      <tr key={i}>
                        <td className="amber">{h.strategy} <span className={`badge ${h.mode === "live" ? "badge-live" : "badge-paper"}`}>{h.mode}</span></td>
                        <td>
                          <span className={`badge ${h.kill_switch ? "badge-neg" : h.status === "running" ? "badge-pos" : "badge-muted"}`}>
                            {h.kill_switch ? "HALTED" : h.status}
                          </span>
                        </td>
                        <td className="r muted">{h.pid}</td>
                        <td className="r">{fmtINR(h.cash)}</td>
                        <td className={`r ${h.equity == null ? "muted" : "pos"}`}>{fmtINR(h.equity)}</td>
                        <td className="r">{h.pending_orders}</td>
                        <td className="muted">{fmtAge(h.ts)}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      {/* Unified Blotter */}
      <div className="panel">
        <div className="panel-head">
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span>UNIFIED EXECUTION BLOTTER</span>
            {(["orders", "fills", "trades"] as const).map((t) => (
              <button
                key={t}
                className={`btn btn-xs ${tab === t ? "btn-amber" : ""}`}
                onClick={() => setTab(t)}
              >
                {t.toUpperCase()}
              </button>
            ))}
          </div>
          <div style={{ display: "flex", gap: 4 }}>
            {(["all", "paper", "live"] as const).map((m) => (
              <button
                key={m}
                className={`btn btn-xs ${modeFilter === m ? "btn-amber" : ""}`}
                onClick={() => setModeFilter(m)}
              >
                {m.toUpperCase()}
              </button>
            ))}
          </div>
        </div>

        <div className="table-wrap">
          <table className="term-table">
            <thead>
              <tr>
                <th>TS</th>
                <th>STRAT</th>
                <th>MODE</th>
                <th>SYMBOL</th>
                <th>SIDE</th>
                <th className="r">QTY</th>
                <th className="r">{tab === "trades" ? "ENTRY / EXIT" : "PRICE / TYPE"}</th>
                <th className="r">{tab === "trades" ? "NET P&L" : "STATUS"}</th>
                <th>REASON</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={9} className="c muted">NO {tab.toUpperCase()} RECORDED</td>
                </tr>
              ) : (
                rows.map((r, i) => (
                  <tr key={i}>
                    <td className="muted">{String(r.ts || r.exit_ts || "")}</td>
                    <td className="amber">{String(r.strategy || "")}</td>
                    <td>
                      <span className={`badge ${r.mode === "live" ? "badge-live" : "badge-paper"}`}>
                        {String(r.mode || "")}
                      </span>
                    </td>
                    <td>{String(r.symbol || "")}</td>
                    <td className={r.side === "BUY" ? "pos" : "neg"}>{String(r.side || "")}</td>
                    <td className="r">{String(r.quantity || "")}</td>
                    <td className="r">
                      {tab === "trades"
                        ? `${fmtNum(Number(r.entry_price))} / ${fmtNum(Number(r.exit_price))}`
                        : r.price
                        ? fmtNum(Number(r.price))
                        : String(r.order_type || "—")}
                    </td>
                    <td className="r">
                      {tab === "trades" ? (
                        <span className={r.net_pnl == null ? "muted" : Number(r.net_pnl) >= 0 ? "pos" : "neg"}>
                          {fmtINR(r.net_pnl != null ? Number(r.net_pnl) : null)}
                        </span>
                      ) : (
                        <span className={`badge ${r.status === "rejected" ? "badge-neg" : r.status ? "badge-pos" : "badge-muted"}`}>
                          {String(r.status || "—")}
                        </span>
                      )}
                    </td>
                    <td className="muted">{String(r.reason || "")}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
