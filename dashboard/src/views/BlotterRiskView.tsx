import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "../api/client";
import { useTerminalStore } from "../store/terminalStore";
import type { DhanAccountSnapshot } from "../types/terminal";
import { fmtINR, fmtNum } from "../utils/format";

export function BlotterRiskView() {
  const { deployments, paperJournal, liveJournal, showToast } = useTerminalStore();
  const [account, setAccount] = useState<DhanAccountSnapshot | null>(null);
  const [modeFilter, setModeFilter] = useState<"all" | "paper" | "live">("all");
  const [tab, setTab] = useState<"orders" | "fills" | "trades">("orders");

  const loadAccount = () => {
    api.dhanAccount().then(setAccount).catch((err) => {
      showToast(err instanceof Error ? err.message : String(err), "err");
    });
  };

  useEffect(() => {
    loadAccount();
  }, []);

  const rows = (() => {
    const p = paperJournal?.[tab] || [];
    const l = liveJournal?.[tab] || [];
    const combined = modeFilter === "paper" ? p : modeFilter === "live" ? l : [...p, ...l];
    return combined.slice(-150).reverse();
  })();

  const funds = account?.funds || {};

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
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
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <span>RISK CIRCUIT BREAKERS (DAILY LOSS UTILIZATION)</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 160 }}>
            <table className="term-table">
              <thead>
                <tr>
                  <th>WORKER</th>
                  <th className="r">DAILY P&amp;L</th>
                  <th className="r">MAX LOSS LIMIT</th>
                  <th>KILL SWITCH</th>
                </tr>
              </thead>
              <tbody>
                {deployments.map((d) => {
                  const pnl = d.heartbeat?.daily_pnl;
                  const limit = d.config.max_loss_per_day_inr;
                  return (
                    <tr key={`${d.strategy}-${d.mode}`}>
                      <td>
                        <span className="amber">{d.strategy}</span>{" "}
                        <span className={`badge ${d.mode === "live" ? "badge-live" : "badge-paper"}`}>{d.mode}</span>
                      </td>
                      <td className={`r ${pnl == null ? "muted" : pnl >= 0 ? "pos" : "neg"}`}>{fmtINR(pnl)}</td>
                      <td className="r muted">{fmtINR(limit)}</td>
                      <td>
                        <span className={`badge ${d.heartbeat?.kill_switch ? "badge-neg" : "badge-pos"}`}>
                          {d.heartbeat?.kill_switch ? "HALTED" : "ARMED"}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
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

        <div className="table-wrap" style={{ maxHeight: 400 }}>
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
