import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { useTerminalStore } from "../../store/terminalStore";
import { Badge } from "../ui/Badge";

type HealthState = ReturnType<typeof useTerminalStore.getState>["health"];

function dbRow(health: NonNullable<HealthState>) {
  return { label: "DB", tone: health.db_ok ? "pos" : "neg", value: health.db_ok ? "OK" : "ERR" } as const;
}

function liveRow(health: HealthState) {
  const on = Boolean(health?.live_trading_enabled);
  return { label: "LIVE TRADING", tone: on ? "live" : "muted", value: on ? "ENABLED" : "OFF" } as const;
}

function outboxRow(health: HealthState) {
  const pending = health ? health.outbox_pending : undefined;
  return { label: "OUTBOX", tone: pending ? "cyan" : "muted", value: pending ?? "—" } as const;
}

function workersRow(health: HealthState) {
  return { label: "WORKERS", tone: "muted" as const, value: health ? health.workers_running : "—" };
}

function realtimeRow(streamConnected: boolean) {
  const [tone, value] = streamConnected ? (["pos", "LIVE"] as const) : (["muted", "OFF"] as const);
  return { label: "REALTIME", tone, value };
}

function statusRows(health: HealthState, streamConnected: boolean) {
  return [
    health ? dbRow(health) : { label: "DB", tone: "neg" as const, value: "—" },
    liveRow(health),
    outboxRow(health),
    workersRow(health),
    realtimeRow(streamConnected),
  ];
}

function SystemPopoverMenu({
  rows,
  apiError,
  density,
  toggleDensity,
}: {
  rows: ReturnType<typeof statusRows>;
  apiError: string | null;
  density: string;
  toggleDensity: () => void;
}) {
  return (
    <div className="sys-pop-menu" role="menu">
      {rows.map((r) => (
        <div key={r.label} className="sys-row"><span>{r.label}</span><Badge tone={r.tone}>{r.value}</Badge></div>
      ))}
      {apiError && <div className="sys-row neg" title={apiError}>API ERROR</div>}
      <div className="sys-row">
        <span>DENSITY</span>
        <button className="btn btn-xs" onClick={toggleDensity} aria-pressed={density === "compact"}>{density.toUpperCase()}</button>
      </div>
    </div>
  );
}

function useOutsideClose(ref: React.RefObject<HTMLDivElement | null>, open: boolean, onClose: () => void) {
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [ref, open, onClose]);
}

const isSystemBad = (apiError: string | null, health: HealthState) => Boolean(apiError) || Boolean(health && !health.db_ok);

export function SystemPopover() {
  const health = useTerminalStore((s) => s.health);
  const streamConnected = useTerminalStore((s) => s.streamConnected);
  const apiError = useTerminalStore((s) => s.apiError);
  const density = useTerminalStore((s) => s.density);
  const toggleDensity = useTerminalStore((s) => s.toggleDensity);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useOutsideClose(ref, open, () => setOpen(false));

  const bad = isSystemBad(apiError, health);
  const rows = statusRows(health, streamConnected);

  return (
    <div className="sys-pop" ref={ref}>
      <button className={`btn btn-xs ${bad ? "btn-neg" : ""}`} onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-haspopup="true">
        SYS <ChevronDown size={10} />
      </button>
      {open && <SystemPopoverMenu rows={rows} apiError={apiError} density={density} toggleDensity={toggleDensity} />}
    </div>
  );
}
