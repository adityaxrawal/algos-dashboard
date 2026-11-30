import { useEffect, useMemo, useRef, useState } from "react";
import { useTerminalStore } from "../../store/terminalStore";

const WORKSPACE_MNEMONICS = [
  { cmd: "FLEET", desc: "F1: Multi-Strategy Fleet Command Matrix" },
  { cmd: "INSTRUMENTS", desc: "F3: Instrument master search & watchlists" },
  { cmd: "BT", desc: "F4: Interactive Backtest & Validation Lab" },
  { cmd: "BLOTTER", desc: "F5: Execution Blotter, Risk & Dhan Account" },
  { cmd: "DATA", desc: "F6: Market data coverage, ingest, gaps & quality" },
  { cmd: "LOGS", desc: "F7: Live Worker Logs & Alerts" },
  { cmd: "SETTINGS", desc: "F8: System Settings, Alerts, Audit & Specs" },
  { cmd: "BROKER", desc: "F9: Dhan connection, token, static IP, pre-flight" },
  { cmd: "SYSTEM", desc: "F10: Health, RT-01 alerts, jobs, workers, logs" },
  { cmd: "ACCOUNT", desc: "F11: Funds, holdings, positions, orders, trades" },
  { cmd: "KILL ALL", desc: "EMERGENCY: Flatten & Halt All Active Workers" },
];

export function CommandPalette() {
  const {
    commandOpen,
    setCommandOpen,
    setWorkspace,
    setSelectedStrategy,
    setKillModalOpen,
    strategySpecs,
    deployments,
  } = useTerminalStore();
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  // Ordered strategy ids from the API spec registry (falls back to deployment order).
  const strategyIds = useMemo(() => {
    const fromSpecs = Object.keys(strategySpecs).sort();
    if (fromSpecs.length) return fromSpecs;
    return Array.from(new Set(deployments.map((d) => d.strategy))).sort();
  }, [strategySpecs, deployments]);

  const mnemonics = useMemo(() => {
    const stratCmds = strategyIds.flatMap((id) => [
      { cmd: `S${strategyIds.indexOf(id) + 1} PAPER`, desc: `F2: ${id} Paper Trading Workspace`, strat: id, mode: "paper" as const },
      { cmd: `S${strategyIds.indexOf(id) + 1} LIVE`, desc: `F2: ${id} Live Trading Workspace`, strat: id, mode: "live" as const },
    ]);
    return [...WORKSPACE_MNEMONICS, ...stratCmds];
  }, [strategyIds]);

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
    if (clean === "FLEET" || clean === "F1") return setWorkspace("F1_FLEET");
    if (clean === "INSTRUMENTS" || clean === "F3") return setWorkspace("F3_INSTRUMENTS");
    if (clean.startsWith("BT") || clean === "F4") return setWorkspace("F4_BACKTEST");
    if (clean === "BLOTTER" || clean === "F5") return setWorkspace("F5_BLOTTER");
    if (clean === "DATA" || clean === "F6") return setWorkspace("F6_DATA");
    if (clean === "LOGS" || clean === "F7") return setWorkspace("F7_LOGS");
    if (clean === "SETTINGS" || clean === "F8") return setWorkspace("F8_SETTINGS");
    if (clean === "BROKER" || clean === "F9") return setWorkspace("F9_BROKER");
    if (clean === "SYSTEM" || clean === "F10") return setWorkspace("F10_SYSTEM");
    if (clean === "ACCOUNT" || clean === "F11") return setWorkspace("F11_ACCOUNT");

    // "S2 LIVE" / "S2 PAPER" / "S2 BT" — index into the ordered spec registry.
    const parts = clean.split(/\s+/);
    const slot = /^S(\d+)$/.exec(parts[0]);
    if (slot) {
      const idx = Number(slot[1]) - 1;
      const strat = strategyIds[idx] ?? parts[0].toLowerCase();
      const mode = parts[1] === "LIVE" ? "live" : parts[1] === "BT" ? "backtest" : "paper";
      setSelectedStrategy(strat, mode);
      setWorkspace("F2_STRATEGY");
      return;
    }
    // Also accept a literal strategy id.
    if (strategyIds.includes(parts[0].toLowerCase())) {
      const mode = parts[1] === "LIVE" ? "live" : parts[1] === "BT" ? "backtest" : "paper";
      setSelectedStrategy(parts[0].toLowerCase(), mode);
      setWorkspace("F2_STRATEGY");
    }
  };

  return (
    <div className="modal-backdrop" onClick={() => setCommandOpen(false)}>
      <div className="modal-box" onClick={(e) => e.stopPropagation()}>
        <div className="panel-head">
          <span>BLOOMBERG COMMAND &lt;GO&gt;</span>
          <span className="muted">ESC TO CLOSE</span>
        </div>
        <div style={{ padding: 8, borderBottom: "1px solid var(--border)" }}>
          <input
            ref={inputRef}
            className="input"
            style={{ width: "100%", fontSize: "var(--fs-table)", padding: "6px 8px" }}
            placeholder="Type mnemonic e.g. S1 LIVE <GO>, BT, BLOTTER, KILL ALL..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") execute(query || filtered[0]?.cmd || "");
              if (e.key === "Escape") setCommandOpen(false);
            }}
          />
        </div>
        <div style={{ overflowY: "auto", maxHeight: "40vh" }}>
          {filtered.map((m) => (
            <button
              key={m.cmd}
              onClick={() => execute(m.cmd)}
              style={{
                display: "flex",
                width: "100%",
                justifyContent: "space-between",
                padding: "7px 10px",
                background: "transparent",
                border: "none",
                borderBottom: "1px solid var(--border)",
                color: "var(--text-primary)",
                fontFamily: "var(--font-mono)",
                fontSize: "var(--fs-chrome)",
                cursor: "pointer",
                textAlign: "left",
              }}
            >
              <span className="amber" style={{ fontWeight: 700 }}>{m.cmd} &lt;GO&gt;</span>
              <span className="muted">{m.desc}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
