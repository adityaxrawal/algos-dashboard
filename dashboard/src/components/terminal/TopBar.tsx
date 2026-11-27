import { useEffect, useState } from "react";
import { Search, ShieldAlert, Terminal, Wifi, WifiOff } from "lucide-react";
import { useTerminalStore } from "../../store/terminalStore";
import { fmtINR, getISTClock } from "../../utils/format";

export function TopBar() {
  const {
    deployments,
    paperJournal,
    liveJournal,
    dhanStatus,
    apiError,
    wsConnected,
    setCommandOpen,
    setKillModalOpen,
  } = useTerminalStore();

  const [clock, setClock] = useState(getISTClock);
  useEffect(() => {
    const id = window.setInterval(() => setClock(getISTClock()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const paperWorkers = deployments.filter((d) => d.mode === "paper" && d.is_running).length;
  const liveWorkers = deployments.filter((d) => d.mode === "live" && d.is_running).length;
  const paperPnl = paperJournal?.kpis.net_pnl;
  const livePnl = liveJournal?.kpis.net_pnl;

  const phaseBadge =
    clock.phase === "LIVE"
      ? "badge-pos"
      : clock.phase === "SQUARE-OFF"
      ? "badge-live"
      : clock.phase === "PRE-OPEN"
      ? "badge-cyan"
      : "badge-muted";

  return (
    <header className="term-topbar">
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <div className="brand-tag">
          <Terminal size={14} />
          <span>ALGOD // TERMINAL</span>
        </div>
        <button className="cmd-trigger" onClick={() => setCommandOpen(true)}>
          <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <Search size={12} />
            <span>S1 &lt;GO&gt; / NIFTY OPT / BT</span>
          </span>
          <span className="muted">⌘K</span>
        </button>
      </div>

      <div className="telemetry-strip">
        <div className="telem-item">
          <span className="muted">{clock.timeStr}</span>
          <span className={`badge ${phaseBadge}`}>{clock.phase}</span>
        </div>

        <div className="telem-item">
          {dhanStatus?.connected ? (
            <span className="badge badge-pos">
              <Wifi size={10} /> DHAN {dhanStatus.client_id_masked}
            </span>
          ) : (
            <span className="badge badge-neg">
              <WifiOff size={10} /> {dhanStatus?.has_credentials ? "DHAN ERR" : "NO CREDS"}
            </span>
          )}
        </div>

        <div className="telem-item">
          <span className="badge badge-paper">PAPER {paperWorkers}/5</span>
          <span className={paperPnl == null ? "muted" : paperPnl >= 0 ? "pos" : "neg"}>{fmtINR(paperPnl)}</span>
        </div>

        <div className="telem-item">
          <span className="badge badge-live">LIVE {liveWorkers}/5</span>
          <span className={livePnl == null ? "muted" : livePnl >= 0 ? "pos" : "neg"}>{fmtINR(livePnl)}</span>
        </div>

        <div className="telem-item">
          <span className={`badge ${wsConnected ? "badge-pos" : "badge-muted"}`}>
            {wsConnected ? "WS LIVE" : "WS OFF"}
          </span>
          {apiError && (
            <span className="badge badge-neg" title={apiError}>
              API ERR
            </span>
          )}
        </div>

        <button className="btn btn-neg btn-xs" onClick={() => setKillModalOpen(true)}>
          <ShieldAlert size={12} />
          KILL ALL
        </button>
      </div>
    </header>
  );
}
