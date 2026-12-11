import { useEffect, useMemo, useState } from "react";
import { Search, ShieldAlert, Terminal, Wifi, WifiOff } from "lucide-react";
import { useTerminalStore } from "../../store/terminalStore";
import { getISTClock } from "../../utils/timeFormat";
import { useTrippedBreakers } from "../../hooks/useBreakers";
import { usePortfolio } from "../../hooks/usePortfolio";
import { useRiskHeadroom } from "../../hooks/useRiskHeadroom";
import { useDataHealth } from "../../hooks/useDataHealth";
import { topBarHealth } from "../../utils/dataHealth";
import { useDataSync } from "../../hooks/useDataSync";
import { syncChip } from "../../utils/dataSync";
import { Badge, Stat } from "../ui";
import { sumDec } from "../../utils/decimal";
import { fmtDec } from "../../utils/decimalFormat";
import type { ModeTotals } from "../../utils/portfolio";
import { SystemPopover } from "./SystemPopover";
import { openDataTab } from "../../utils/dataTabs";

function PnlCell({ label, t, tone }: { label: string; t: ModeTotals; tone: "paper" | "live" }) {
  const idle = t.deployments === 0;
  return (
    <div className="telem-item strip-cell" title={`${label}: today realized ${fmtDec(t.todayRealized, { inr: true })} + unrealized ${fmtDec(t.unrealized, { inr: true })} · since start ${fmtDec(t.total, { inr: true })} · ${t.deployments} active`}>
      <span className={`strip-label ${tone === "live" ? "neg" : "violet"}`}>{label}</span>
      {idle ? <span className="muted">—</span> : t.loaded ? <Stat value={t.todayTotal} signed inr dp={0} /> : <span className="muted">…</span>}
    </div>
  );
}

const PHASE_TONE = {
  LIVE: "pos",
  "SQUARE-OFF": "live",
  "PRE-OPEN": "cyan",
  CLOSED: "muted",
} as const;

const RISK_TONE = {
  crit: "neg",
  warn: "amber",
  ok: "pos",
  off: "muted",
  unknown: "muted",
  none: "muted",
} as const;

function useSyncedClock(serverTimeIst?: string | null) {
  const serverSkewMs = useMemo(() => {
    if (!serverTimeIst) return 0;
    const t = new Date(serverTimeIst).getTime();
    return Number.isFinite(t) ? t - Date.now() : 0;
  }, [serverTimeIst]);
  const [clock, setClock] = useState(() => getISTClock(Date.now() + serverSkewMs));
  useEffect(() => {
    const tick = () => setClock(getISTClock(Date.now() + serverSkewMs));
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [serverSkewMs]);
  return clock;
}

function riskStripDisplay(
  tripped: { label: string }[],
  risk: ReturnType<typeof useRiskHeadroom>,
) {
  if (tripped.length > 0) {
    return { tone: "neg", title: `Breaker tripped: ${tripped.map((b) => b.label).join(", ")}`, text: "BREAKER TRIPPED" };
  }
  if (risk.worst.level === "none") {
    return { tone: RISK_TONE.none, title: "No global limits set", text: "no limits" };
  }
  const pct = Math.round(risk.worst.pct);
  return { tone: RISK_TONE[risk.worst.level], title: `Closest to limit: ${risk.worst.label} at ${pct}%`, text: `${pct}% ${risk.worst.label}` };
}

function RiskStripButton({ onClick }: { onClick: () => void }) {
  const risk = useRiskHeadroom();
  const tripped = useTrippedBreakers();
  const { tone, title, text } = riskStripDisplay(tripped, risk);

  return (
    <button className="telem-item strip-cell strip-btn" onClick={onClick} title={title}>
      <span className="strip-label">RISK</span>
      <span className={`mono ${tone}`}>{text}</span>
    </button>
  );
}

function DhanStripBadge({ status }: { status: ReturnType<typeof useTerminalStore.getState>["dhanStatus"] }) {
  if (!status) return <Badge tone="neg"><WifiOff size={10} /> NO CREDS</Badge>;
  if (status.connected) {
    return <Badge tone="pos"><Wifi size={10} /> DHAN {status.client_id_masked}</Badge>;
  }
  return <Badge tone="neg"><WifiOff size={10} /> {status.has_credentials ? "DHAN ERR" : "NO CREDS"}</Badge>;
}

function KillStripButton({ killEngaged, killReason, onClick }: { killEngaged: boolean; killReason: string | null; onClick: () => void }) {
  return (
    <button className="telem-item strip-cell strip-btn" onClick={onClick} title={killReason ?? "Global kill switch"}>
      <span className="strip-label">KILL</span>
      <Badge tone={killEngaged ? "neg" : "muted"}>{killEngaged ? "ENGAGED" : "OFF"}</Badge>
    </button>
  );
}

function SyncChip({ onClick }: { onClick: () => void }) {
  const chip = syncChip(useDataSync().data);
  return (
    <button className="telem-item strip-cell strip-btn" onClick={onClick} title={chip.title} data-testid="sync-chip" data-state={chip.state}>
      <Badge tone={chip.tone}>{chip.text}</Badge>
    </button>
  );
}

function TelemetryStrip() {
  const health = useTerminalStore((s) => s.health);
  const dhanStatus = useTerminalStore((s) => s.dhanStatus);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const { portfolio } = usePortfolio();
  const risk = useRiskHeadroom();
  const dataBadge = topBarHealth(useDataHealth().data);
  const clock = useSyncedClock(health?.server_time_ist);

  return (
    <div className="telemetry-strip">
      <PnlCell label="PAPER P&L TODAY" t={portfolio.paper} tone="paper" />
      <PnlCell label="LIVE P&L TODAY" t={portfolio.live} tone="live" />
      <div className="telem-item strip-cell telem-secondary" title="Live MTM / option notional exposure, paper + live">
        <span className="strip-label">EXPOSURE</span>
        <Stat value={sumDec([portfolio.paper.exposure, portfolio.live.exposure])} inr dp={0} />
      </div>
      <RiskStripButton onClick={() => setWorkspace("F5_BLOTTER")} />
      <button className="telem-item strip-cell strip-btn" onClick={() => { setWorkspace("F6_DATA"); openDataTab("health"); }} title={dataBadge.title} data-testid="data-health-dot">
        <span className="strip-label">DATA</span>
        <Badge tone={dataBadge.tone}>{dataBadge.label.replace(/^DATA /, "")}</Badge>
      </button>
      <SyncChip onClick={() => { setWorkspace("F6_DATA"); openDataTab("health"); }} />
      <KillStripButton killEngaged={risk.killEngaged} killReason={risk.killReason} onClick={() => setWorkspace("F5_BLOTTER")} />
      <button className="telem-item strip-cell strip-btn" onClick={() => setWorkspace("F9_BROKER")}>
        <DhanStripBadge status={dhanStatus} />
      </button>
      <div className="telem-item strip-cell">
        <span className="muted">{clock.timeStr}</span>
        <Badge tone={PHASE_TONE[clock.phase]}>{clock.phase}</Badge>
      </div>
    </div>
  );
}

export function TopBar() {
  const setCommandOpen = useTerminalStore((s) => s.setCommandOpen);
  const setKillModalOpen = useTerminalStore((s) => s.setKillModalOpen);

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
        <TelemetryStrip />
        <SystemPopover />
        <button className="btn btn-neg btn-xs topbar-kill" onClick={() => setKillModalOpen(true)}>
          <ShieldAlert size={12} />
          KILL ALL
        </button>
      </div>
    </header>
  );
}
