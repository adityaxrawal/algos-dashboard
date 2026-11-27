import { useEffect } from "react";
import { connectTerminalWS } from "./api/ws";
import { CommandPalette } from "./components/terminal/CommandPalette";
import { SideRail } from "./components/terminal/SideRail";
import { TopBar } from "./components/terminal/TopBar";
import { useTerminalStore } from "./store/terminalStore";
import type { MarketQuote, TelemetryEvent, WorkspaceId } from "./types/terminal";
import { BacktestLabView } from "./views/BacktestLabView";
import { BlotterRiskView } from "./views/BlotterRiskView";
import { DataPipelineView } from "./views/DataPipelineView";
import { FleetView } from "./views/FleetView";
import { LogsView } from "./views/LogsView";
import { MarketsFnOView } from "./views/MarketsFnOView";
import { StrategyTerminalView } from "./views/StrategyTerminalView";

const FKEY_MAP: Record<string, WorkspaceId> = {
  F1: "F1_FLEET",
  F2: "F2_STRATEGY",
  F3: "F3_MARKETS",
  F4: "F4_BACKTEST",
  F5: "F5_BLOTTER",
  F6: "F6_DATA",
  F7: "F7_LOGS",
};

function App() {
  const workspace = useTerminalStore((s) => s.workspace);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const setCommandOpen = useTerminalStore((s) => s.setCommandOpen);
  const killModalOpen = useTerminalStore((s) => s.killModalOpen);
  const setKillModalOpen = useTerminalStore((s) => s.setKillModalOpen);
  const killAll = useTerminalStore((s) => s.killAll);
  const refreshCore = useTerminalStore((s) => s.refreshCore);
  const refreshBacktests = useTerminalStore((s) => s.refreshBacktests);
  const pushTelemetryEvent = useTerminalStore((s) => s.pushTelemetryEvent);
  const setQuotes = useTerminalStore((s) => s.setQuotes);
  const setWsConnected = useTerminalStore((s) => s.setWsConnected);
  const toast = useTerminalStore((s) => s.toast);

  useEffect(() => {
    refreshCore();
    refreshBacktests();
    const id = window.setInterval(refreshCore, 5000);

    const closeTelem = connectTerminalWS(
      "/ws/telemetry",
      (msg) => {
        if (msg && typeof msg === "object" && "type" in msg) {
          pushTelemetryEvent(msg as TelemetryEvent);
        }
      },
      setWsConnected,
    );
    const closeMarket = connectTerminalWS("/ws/market", (msg) => {
      if (msg && typeof msg === "object" && "quotes" in msg) {
        setQuotes((msg as { quotes: MarketQuote[] }).quotes || []);
      }
    });

    return () => {
      window.clearInterval(id);
      closeTelem();
      closeMarket();
    };
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen(true);
        return;
      }
      if (e.key === "/" && document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "TEXTAREA") {
        e.preventDefault();
        setCommandOpen(true);
        return;
      }
      if (FKEY_MAP[e.key]) {
        e.preventDefault();
        setWorkspace(FKEY_MAP[e.key]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="term-shell">
      <TopBar />
      <SideRail />
      <main className="term-main">
        {workspace === "F1_FLEET" && <FleetView />}
        {workspace === "F2_STRATEGY" && <StrategyTerminalView />}
        {workspace === "F3_MARKETS" && <MarketsFnOView />}
        {workspace === "F4_BACKTEST" && <BacktestLabView />}
        {workspace === "F5_BLOTTER" && <BlotterRiskView />}
        {workspace === "F6_DATA" && <DataPipelineView />}
        {workspace === "F7_LOGS" && <LogsView />}
      </main>

      <footer className="term-footer">
        <span>F1:FLEET · F2:STRATEGY · F3:MARKETS · F4:BACKTEST · F5:BLOTTER · F6:DATA · F7:LOGS · ⌘K:COMMAND</span>
        <span className={toast?.level === "err" ? "neg" : toast?.level === "ok" ? "pos" : "amber"}>
          {toast ? toast.text : "READY"}
        </span>
      </footer>

      <CommandPalette />

      {killModalOpen && (
        <div className="modal-backdrop" onClick={() => setKillModalOpen(false)}>
          <div className="modal-box" style={{ maxWidth: 440, borderColor: "var(--neg)" }} onClick={(e) => e.stopPropagation()}>
            <div className="panel-head" style={{ color: "var(--neg)" }}>
              <span>EMERGENCY KILL-SWITCH / FLATTEN ALL</span>
            </div>
            <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="mono">
                This will immediately engage all risk kill-switches, square off all open INTRADAY positions, and halt every running Paper &amp; Live worker.
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button className="btn" onClick={() => setKillModalOpen(false)}>CANCEL</button>
                <button className="btn btn-neg" onClick={killAll}>CONFIRM KILL ALL</button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
