import { useEffect, useRef, useState } from "react";
import type { WorkspaceId } from "../../types/terminal";
import { useTerminalStore } from "../../store/terminalStore";
import { ModalDialog } from "../ui/ModalDialog";

const WORKSPACE_MNEMONICS = [
  { cmd: "MONITOR", desc: "`: Cockpit — P&L, positions, orders, risk headroom, what needs attention" },
  { cmd: "FLEET", desc: "F1: Paper deployments (create, start, pause, stop, positions, orders, P&L)" },
  { cmd: "STRATEGY", desc: "F2: Strategy library" },
  { cmd: "INSTRUMENTS", desc: "F3: Instrument master search & watchlists" },
  { cmd: "BT", desc: "F4: Interactive Backtest & Validation Lab" },
  { cmd: "BLOTTER", desc: "F5: Blotter, global limits & kill switch" },
  { cmd: "DATA", desc: "F6: Market data coverage, ingest, gaps & quality" },
  { cmd: "LOGS", desc: "F7: Live Worker Logs & Alerts" },
  { cmd: "SETTINGS", desc: "F8: System Settings, Alerts, Audit & Specs" },
  { cmd: "BROKER", desc: "F9: Dhan connection, token, static IP, pre-flight" },
  { cmd: "SYSTEM", desc: "F10: Health, RT-01 alerts, jobs, workers, logs" },
  { cmd: "ACCOUNT", desc: "F11: Funds, holdings, positions, orders, trades" },
  { cmd: "RESEARCH", desc: "F12: Optimiser, walk-forward & overfitting statistics" },
  { cmd: "LIBRARY", desc: "F13: Strategy library — preregs, data coverage, §6.2 gate batches" },
  { cmd: "KILL ALL", desc: "EMERGENCY: engage the global kill switch (pause all deployments)" },
];

const COMMAND_MAP: Record<string, WorkspaceId> = {
  MONITOR: "MONITOR", HOME: "MONITOR",
  FLEET: "F1_FLEET", F1: "F1_FLEET",
  STRATEGY: "F2_STRATEGY", F2: "F2_STRATEGY",
  INSTRUMENTS: "F3_INSTRUMENTS", F3: "F3_INSTRUMENTS",
  F4: "F4_BACKTEST",
  BLOTTER: "F5_BLOTTER", F5: "F5_BLOTTER",
  DATA: "F6_DATA", F6: "F6_DATA",
  LOGS: "F7_LOGS", F7: "F7_LOGS",
  SETTINGS: "F8_SETTINGS", F8: "F8_SETTINGS",
  BROKER: "F9_BROKER", F9: "F9_BROKER",
  SYSTEM: "F10_SYSTEM", F10: "F10_SYSTEM",
  ACCOUNT: "F11_ACCOUNT", F11: "F11_ACCOUNT",
  RESEARCH: "F12_RESEARCH", RS: "F12_RESEARCH", F12: "F12_RESEARCH",
  LIBRARY: "F13_LIBRARY", LIB: "F13_LIBRARY", F13: "F13_LIBRARY",
};

const resolveWorkspace = (clean: string): WorkspaceId | undefined =>
  clean.startsWith("BT") ? "F4_BACKTEST" : COMMAND_MAP[clean];

const executeCommand = (raw: string, setWorkspace: (ws: WorkspaceId) => void, setKillModalOpen: (v: boolean) => void) => {
  const clean = raw.replace(/<GO>/gi, "").trim().toUpperCase();
  if (!clean) return;
  if (clean === "KILL ALL") {
    setKillModalOpen(true);
    return;
  }
  const target = resolveWorkspace(clean);
  if (target) setWorkspace(target);
};

function handleInputKey(
  e: React.KeyboardEvent<HTMLInputElement>,
  fallbackCmd: string,
  query: string,
  execute: (raw: string) => void,
  close: () => void,
) {
  if (e.key === "Enter") execute(query || fallbackCmd);
  else if (e.key === "Escape") close();
}

export function CommandPalette() {
  const { commandOpen, setCommandOpen, setWorkspace, setKillModalOpen } = useTerminalStore();
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  const mnemonics = WORKSPACE_MNEMONICS;

  useEffect(() => {
    if (commandOpen) {
      setQuery("");
      const id = window.setTimeout(() => inputRef.current?.focus(), 20);
      return () => window.clearTimeout(id);
    }
  }, [commandOpen]);

  if (!commandOpen) return null;

  const filtered = mnemonics.filter(
    (m) =>
      m.cmd.toLowerCase().includes(query.toLowerCase()) ||
      m.desc.toLowerCase().includes(query.toLowerCase())
  );

  const execute = (raw: string) => {
    setCommandOpen(false);
    executeCommand(raw, setWorkspace, setKillModalOpen);
  };

  return (
    <ModalDialog ariaLabel="Command palette" onClose={() => setCommandOpen(false)}>
        <div className="panel-head">
          <span>BLOOMBERG COMMAND &lt;GO&gt;</span>
          <span className="muted">ESC TO CLOSE</span>
        </div>
        <div className="u-p-8px u-bb-1px-solid-border">
          <label htmlFor="command-palette-input" className="muted mono u-fs-chrome">COMMAND</label>
          <input
            id="command-palette-input"
            ref={inputRef}
            className="input u-w-100 u-fs-table u-p-6px-8px"
            placeholder="Type mnemonic e.g. FLEET, BT, BLOTTER, KILL ALL..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => handleInputKey(e, filtered[0]?.cmd ?? "", query, execute, () => setCommandOpen(false))}
          />
        </div>
        <div className="u-ovy-auto u-maxh-40vh">
          {filtered.map((m) => (
            <button
              key={m.cmd}
              onClick={() => execute(m.cmd)}
              className="u-d-flex u-w-100 u-jc-space-between u-p-7px-10px u-bg-transparent u-b-none u-bb-1px-solid-border u-c-text-primary u-ff-font-mono u-fs-chrome u-cur-pointer u-ta-left"
            >
              <span className="amber u-fw--700">{m.cmd} &lt;GO&gt;</span>
              <span className="muted">{m.desc}</span>
            </button>
          ))}
        </div>
    </ModalDialog>
  );
}
