import { useEffect, useMemo, useState } from "react";
import { Search, ShieldAlert, Terminal, Wifi, WifiOff } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { v1 } from "../../api/v1";
import { depKeys } from "../../hooks/useDeploymentStream";
import { useTerminalStore } from "../../store/terminalStore";
import { getISTClock } from "../../utils/format";

export function TopBar() {
  const {
    health,
    dhanStatus,
    apiError,
    streamConnected,
    railOpen,
    setRailOpen,
    setCommandOpen,
    setKillModalOpen,
  } = useTerminalStore();

  // Keep the displayed clock synchronised to the server's IST clock:
  // skew = server_time_ist - local now, recomputed whenever /api/health refreshes.
  const serverSkewMs = useMemo(() => {
    if (!health?.server_time_ist) return 0;
    const t = new Date(health.server_time_ist).getTime();
    return Number.isFinite(t) ? t - Date.now() : 0;
  }, [health?.server_time_ist]);

  const [clock, setClock] = useState(() => getISTClock(Date.now() + serverSkewMs));
  useEffect(() => {
    const tick = () => setClock(getISTClock(Date.now() + serverSkewMs));
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [serverSkewMs]);

  const depsQ = useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ limit: 100 }), refetchInterval: 10_000 });
  const riskQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const deps = depsQ.data?.items ?? [];
  const paperRunning = deps.filter((d) => d.mode === "paper" && d.state === "running").length;
  const paperTotal = deps.filter((d) => d.mode === "paper").length;
  const killEngaged = riskQ.data?.kill_switch.engaged ?? false;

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
      <div className="topbar-left">
        <button
          className="rail-toggle"
          onClick={() => setRailOpen(!railOpen)}
          title="Toggle navigation rail"
          aria-label="Toggle navigation rail"
        >
          ☰
        </button>
        <div className="brand-tag">
          <Terminal size={14} />
          <span>ALGOD // TERMINAL</span>
        </div>
        <button className="cmd-trigger" onClick={() => setCommandOpen(true)}>
          <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <Search size={12} />
            <span className="cmd-label">FLEET / BT / BLOTTER</span>
          </span>
          <span className="muted">⌘K</span>
        </button>
      </div>

      <div className="topbar-right">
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
            <span className="badge badge-paper">PAPER {paperRunning}/{paperTotal}</span>
            {killEngaged && <span className="badge badge-neg">KILL ON</span>}
          </div>

          {/* /api/health-backed system strip */}
          <div className="telem-item">
            <span className={`badge ${health?.db_ok ? "badge-pos" : "badge-neg"}`}>
              DB {health ? (health.db_ok ? "OK" : "ERR") : "—"}
            </span>
            <span className={`badge telem-secondary ${health?.live_trading_enabled ? "badge-live" : "badge-muted"}`}>
              {health?.live_trading_enabled ? "LIVE ENABLED" : "LIVE OFF"}
            </span>
            <span className={`badge telem-secondary ${health?.outbox_pending ? "badge-cyan" : "badge-muted"}`} title="Pending alert emails">
              OUTBOX {health?.outbox_pending ?? "—"}
            </span>
            <span className="badge badge-muted telem-secondary" title="Running worker threads">
              WRK {health?.workers_running ?? "—"}
            </span>
          </div>

          <div className="telem-item">
            <span className={`badge ${streamConnected ? "badge-pos" : "badge-muted"}`}>
              {streamConnected ? "RT LIVE" : "RT OFF"}
            </span>
            {apiError && (
              <span className="badge badge-neg" title={apiError}>
                API ERR
              </span>
            )}
          </div>
        </div>

        <button className="btn btn-neg btn-xs topbar-kill" onClick={() => setKillModalOpen(true)}>
          <ShieldAlert size={12} />
          KILL ALL
        </button>
      </div>
    </header>
  );
}
