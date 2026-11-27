import { useEffect, useRef, useState } from "react";
import { useTerminalStore } from "../../store/terminalStore";

const MNEMONICS = [
  { cmd: "FLEET", desc: "F1: Multi-Strategy Fleet Command Matrix" },
  { cmd: "S1 PAPER", desc: "F2: s1-orb Paper Trading Workspace" },
  { cmd: "S1 LIVE", desc: "F2: s1-orb Live Trading Workspace" },
  { cmd: "S2 PAPER", desc: "F2: s2-vwap Paper Trading Workspace" },
  { cmd: "S3 PAPER", desc: "F2: s3-momentum Paper Trading Workspace" },
  { cmd: "S4 PAPER", desc: "F2: s4-gap Paper Trading Workspace" },
  { cmd: "S5 PAPER", desc: "F2: s5-squeeze Paper Trading Workspace" },
  { cmd: "NIFTY OPT", desc: "F3: Dhan Equity & F&O Option Chain Desk" },
  { cmd: "BT", desc: "F4: Interactive Backtest & Validation Lab" },
  { cmd: "BLOTTER", desc: "F5: Execution Blotter, Risk & Dhan Account" },
  { cmd: "DATA", desc: "F6: BarStore Parquet & Ingestion Pipeline" },
  { cmd: "LOGS", desc: "F7: Live Worker Logs & Alerts" },
  { cmd: "KILL ALL", desc: "EMERGENCY: Flatten & Halt All Active Workers" },
];

export function CommandPalette() {
  const { commandOpen, setCommandOpen, setWorkspace, setSelectedStrategy, setKillModalOpen } =
    useTerminalStore();
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (commandOpen) {
      setQuery("");
      window.setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [commandOpen]);

  if (!commandOpen) return null;

  const filtered = MNEMONICS.filter(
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
    if (clean === "NIFTY OPT" || clean === "MARKETS" || clean === "F3") return setWorkspace("F3_MARKETS");
    if (clean.startsWith("BT") || clean === "F4") return setWorkspace("F4_BACKTEST");
    if (clean === "BLOTTER" || clean === "F5") return setWorkspace("F5_BLOTTER");
    if (clean === "DATA" || clean === "F6") return setWorkspace("F6_DATA");
    if (clean === "LOGS" || clean === "F7") return setWorkspace("F7_LOGS");

    const stratMap: Record<string, string> = {
      S1: "s1-orb",
      S2: "s2-vwap",
      S3: "s3-momentum",
      S4: "s4-gap",
      S5: "s5-squeeze",
    };
    const parts = clean.split(/\s+/);
    const strat = stratMap[parts[0]] || (parts[0].startsWith("S") ? parts[0].toLowerCase() : null);
    if (strat) {
      const mode = parts[1] === "LIVE" ? "live" : parts[1] === "BT" ? "backtest" : "paper";
      setSelectedStrategy(strat, mode);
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
            style={{ width: "100%", fontSize: 13, padding: "6px 8px" }}
            placeholder="Type mnemonic e.g. S1 LIVE <GO>, NIFTY OPT, BT, KILL ALL..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") execute(query || filtered[0]?.cmd || "");
              if (e.key === "Escape") setCommandOpen(false);
            }}
          />
        </div>
        <div style={{ overflowY: "auto", maxHeight: 340 }}>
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
                fontSize: 11,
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
