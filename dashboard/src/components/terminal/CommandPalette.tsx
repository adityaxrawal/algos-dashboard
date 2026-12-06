import { useEffect, useRef, useState } from "react";
import { useTerminalStore } from "../../store/terminalStore";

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
  { cmd: "KILL ALL", desc: "EMERGENCY: engage the global kill switch (pause all deployments)" },
];

export function CommandPalette() {
  const { commandOpen, setCommandOpen, setWorkspace, setKillModalOpen } = useTerminalStore();
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  const mnemonics = WORKSPACE_MNEMONICS;

  useEffect(() => {
    if (commandOpen) {
      setQuery("");
      window.setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [commandOpen]);

  if (!commandOpen) return null;

  const filtered = mnemonics.filter(
    (m) =>
      m.cmd.toLowerCase().includes(query.toLowerCase()) ||
      m.desc.toLowerCase().includes(query.toLowerCase())
  );

  const execute = (raw: string) => {
    const clean = raw.replace(/<GO>/gi, "").trim().toUpperCase();
    setCommandOpen(false);
    if (!clean) return;
    if (clean === "KILL ALL") {
      setKillModalOpen(true);
      return;
    }
    if (clean === "MONITOR" || clean === "HOME") return setWorkspace("MONITOR");
    if (clean === "FLEET" || clean === "F1") return setWorkspace("F1_FLEET");
    if (clean === "STRATEGY" || clean === "F2") return setWorkspace("F2_STRATEGY");
    if (clean === "INSTRUMENTS" || clean === "F3") return setWorkspace("F3_INSTRUMENTS");
    if (clean.startsWith("BT") || clean === "F4") return setWorkspace("F4_BACKTEST");
    if (clean === "BLOTTER" || clean === "F5") return setWorkspace("F5_BLOTTER");
    if (clean === "DATA" || clean === "F6") return setWorkspace("F6_DATA");
    if (clean === "LOGS" || clean === "F7") return setWorkspace("F7_LOGS");
    if (clean === "SETTINGS" || clean === "F8") return setWorkspace("F8_SETTINGS");
    if (clean === "BROKER" || clean === "F9") return setWorkspace("F9_BROKER");
    if (clean === "SYSTEM" || clean === "F10") return setWorkspace("F10_SYSTEM");
    if (clean === "ACCOUNT" || clean === "F11") return setWorkspace("F11_ACCOUNT");
    if (clean === "RESEARCH" || clean === "RS" || clean === "F12") return setWorkspace("F12_RESEARCH");
  };

  return (
    <div className="modal-backdrop" role="presentation" onClick={() => setCommandOpen(false)}>
      <div className="modal-box" role="dialog" aria-modal="true" aria-label="Command palette" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { if (e.key === "Escape") setCommandOpen(false); }}>
        <div className="panel-head">
          <span>BLOOMBERG COMMAND &lt;GO&gt;</span>
          <span className="muted">ESC TO CLOSE</span>
        </div>
        <div className="u-p-8px u-bb-1px-solid-border">
          <input
            ref={inputRef}
            className="input u-w-100 u-fs-table u-p-6px-8px"

            placeholder="Type mnemonic e.g. FLEET, BT, BLOTTER, KILL ALL..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") execute(query || filtered[0]?.cmd || "");
              if (e.key === "Escape") setCommandOpen(false);
            }}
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
      </div>
    </div>
  );
}
