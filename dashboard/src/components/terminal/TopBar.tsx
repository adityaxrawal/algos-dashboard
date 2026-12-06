import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, Search, ShieldAlert, Terminal, Wifi, WifiOff } from "lucide-react";
import { v1 } from "../../api/v1";
import { useTerminalStore } from "../../store/terminalStore";
import { getISTClock } from "../../utils/format";
import { useRiskHeadroom, usePortfolio } from "../../hooks/usePortfolio";
import { useDataHealth } from "../../hooks/useDataHealth";
import { topBarHealth } from "../../utils/dataHealth";
import { Badge, Stat } from "../ui";
import { fmtDec, sumDec } from "../../utils/decimal";
import type { ModeTotals } from "../../utils/portfolio";

function PnlCell({ label, t, tone }: { label: string; t: ModeTotals; tone: "paper" | "live" }) {
  const idle = t.deployments === 0;
  return (
    <div className="telem-item strip-cell" title={`${label}: today realized ${fmtDec(t.todayRealized, { inr: true })} + unrealized ${fmtDec(t.unrealized, { inr: true })} · since start ${fmtDec(t.total, { inr: true })} · ${t.deployments} active`}>
      <span className={`strip-label ${tone === "live" ? "neg" : "violet"}`}>{label}</span>
      {idle ? <span className="muted">—</span> : t.loaded ? <Stat value={t.todayTotal} signed inr dp={0} /> : <span className="muted">…</span>}
    </div>
  );
}

function SystemPopover() {
  const health = useTerminalStore((s) => s.health);
  const streamConnected = useTerminalStore((s) => s.streamConnected);
  const apiError = useTerminalStore((s) => s.apiError);
  const density = useTerminalStore((s) => s.density);
  const toggleDensity = useTerminalStore((s) => s.toggleDensity);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [open]);
  const bad = !!apiError || (health ? !health.db_ok : false);
  return (
    <div className="sys-pop" ref={ref}>
      <button className={`btn btn-xs ${bad ? "btn-neg" : ""}`} onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-haspopup="true">
        SYS <ChevronDown size={10} />
      </button>
      {open && (
        <div className="sys-pop-menu" role="menu">
          <div className="sys-row"><span>DB</span><Badge tone={health?.db_ok ? "pos" : "neg"}>{health ? (health.db_ok ? "OK" : "ERR") : "—"}</Badge></div>
          <div className="sys-row"><span>LIVE TRADING</span><Badge tone={health?.live_trading_enabled ? "live" : "muted"}>{health?.live_trading_enabled ? "ENABLED" : "OFF"}</Badge></div>
          <div className="sys-row"><span>OUTBOX</span><Badge tone={health?.outbox_pending ? "cyan" : "muted"}>{health?.outbox_pending ?? "—"}</Badge></div>
          <div className="sys-row"><span>WORKERS</span><Badge tone="muted">{health?.workers_running ?? "—"}</Badge></div>
          <div className="sys-row"><span>REALTIME</span><Badge tone={streamConnected ? "pos" : "muted"}>{streamConnected ? "LIVE" : "OFF"}</Badge></div>
          {apiError && <div className="sys-row neg" title={apiError}>API ERROR</div>}
          <div className="sys-row"><span>DENSITY</span><button className="btn btn-xs" onClick={toggleDensity} aria-pressed={density === "compact"}>{density.toUpperCase()}</button></div>
        </div>
      )}
    </div>
  );
}

export function TopBar() {
  const health = useTerminalStore((s) => s.health);
  const dhanStatus = useTerminalStore((s) => s.dhanStatus);
  const setCommandOpen = useTerminalStore((s) => s.setCommandOpen);
  const setKillModalOpen = useTerminalStore((s) => s.setKillModalOpen);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const { portfolio } = usePortfolio();
  const risk = useRiskHeadroom();
  const dataBadge = topBarHealth(useDataHealth().data);

  // Keep the displayed clock synchronised to the server's IST clock.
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

  const breakersQ = useQuery({ queryKey: ["v1", "risk", "breakers"], queryFn: v1.riskBreakers, refetchInterval: 15_000, staleTime: 10_000 });
  const trippedBreakers = (breakersQ.data?.items ?? []).filter((b) => b.tripped);
  const phaseBadge =
    clock.phase === "LIVE" ? "pos" : clock.phase === "SQUARE-OFF" ? "live" : clock.phase === "PRE-OPEN" ? "cyan" : "muted";
  const riskTone = trippedBreakers.length > 0 || risk.worst.level === "crit" ? "neg" : risk.worst.level === "warn" ? "amber" : risk.worst.level === "ok" ? "pos" : "muted";

  return (
    <header className="term-topbar">
      <div className="topbar-left">
        <div className="brand-tag"><Terminal size={14} /><span>ALGOD // TERMINAL</span></div>
        <button className="cmd-trigger" onClick={() => setCommandOpen(true)}>
          <span className="row"><Search size={12} /><span className="cmd-label">GO TO…</span></span>
          <span className="muted">⌘K</span>
        </button>
      </div>

      <div className="topbar-right">
        <div className="telemetry-strip">
          <PnlCell label="PAPER P&L TODAY" t={portfolio.paper} tone="paper" />
          <PnlCell label="LIVE P&L TODAY" t={portfolio.live} tone="live" />
          <div className="telem-item strip-cell telem-secondary" title="Live MTM / option notional exposure, paper + live">
            <span className="strip-label">EXPOSURE</span>
            <Stat value={sumDec([portfolio.paper.exposure, portfolio.live.exposure])} inr dp={0} />
          </div>
          <button
            className="telem-item strip-cell strip-btn"
            onClick={() => setWorkspace("F5_BLOTTER")}
            title={trippedBreakers.length > 0 ? `Breaker tripped: ${trippedBreakers.map((b) => b.label).join(", ")}` : risk.worst.level === "none" ? "No global limits set" : `Closest to limit: ${risk.worst.label} at ${Math.round(risk.worst.pct)}%`}
          >
            <span className="strip-label">RISK</span>
            <span className={`mono ${riskTone}`}>
              {trippedBreakers.length > 0 ? "BREAKER TRIPPED" : risk.worst.level === "none" ? "no limits" : `${Math.round(risk.worst.pct)}% ${risk.worst.label}`}
            </span>
          </button>
          <button className="telem-item strip-cell strip-btn" onClick={() => setWorkspace("F6_DATA")} title={dataBadge.title} data-testid="data-health-dot">
            <span className="strip-label">DATA</span>
            <Badge tone={dataBadge.tone}>{dataBadge.label.replace(/^DATA /, "")}</Badge>
          </button>
          <button className="telem-item strip-cell strip-btn" onClick={() => setWorkspace("F5_BLOTTER")} title={risk.killReason ?? "Global kill switch"}>
            <span className="strip-label">KILL</span>
            <Badge tone={risk.killEngaged ? "neg" : "muted"}>{risk.killEngaged ? "ENGAGED" : "OFF"}</Badge>
          </button>
          <button className="telem-item strip-cell strip-btn" onClick={() => setWorkspace("F9_BROKER")}>
            {dhanStatus?.connected ? (
              <Badge tone="pos"><Wifi size={10} /> DHAN {dhanStatus.client_id_masked}</Badge>
            ) : (
              <Badge tone="neg"><WifiOff size={10} /> {dhanStatus?.has_credentials ? "DHAN ERR" : "NO CREDS"}</Badge>
            )}
          </button>
          <div className="telem-item strip-cell">
            <span className="muted">{clock.timeStr}</span>
            <Badge tone={phaseBadge}>{clock.phase}</Badge>
          </div>
        </div>
        <SystemPopover />
        <button className="btn btn-neg btn-xs topbar-kill" onClick={() => setKillModalOpen(true)}>
          <ShieldAlert size={12} />
          KILL ALL
        </button>
      </div>
    </header>
  );
}
