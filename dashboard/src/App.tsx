import { useEffect, useState } from "react";
import { connectTerminalWS } from "./api/ws";
import { CommandPalette } from "./components/terminal/CommandPalette";
import { ErrorBoundary } from "./components/terminal/ErrorBoundary";
import { SideRail } from "./components/terminal/SideRail";
import { Chrome } from "./components/terminal/Chrome";
import { HelpOverlay } from "./components/terminal/HelpOverlay";
import { StatusBar } from "./components/terminal/StatusBar";
import { useDeploymentStream } from "./hooks/useDeploymentStream";
import { useTerminalStore } from "./store/terminalStore";
import { WORKSPACES } from "./workspaces";
import type { TelemetryEvent, WorkspaceId } from "./types/terminal";
import { BacktestLabView } from "./views/BacktestLabView";
import { BlotterRiskView } from "./views/BlotterRiskView";
import { BrokerView } from "./views/BrokerView";
import { DataPipelineView } from "./views/DataPipelineView";
import { AccountView } from "./views/AccountView";
import { ResearchView } from "./views/research/ResearchView";
import { FleetView } from "./views/FleetView";
import { MonitorView } from "./views/monitor/MonitorView";
import { InstrumentsView } from "./views/InstrumentsView";
import { LogsView } from "./views/LogsView";
import { SettingsView } from "./views/SettingsView";
import { SystemView } from "./views/SystemView";
import { StrategyTerminalView } from "./views/StrategyTerminalView";

const FKEY_MAP: Record<string, WorkspaceId> = {
  "`": "MONITOR",
  F1: "F1_FLEET",
  F2: "F2_STRATEGY",
  F3: "F3_INSTRUMENTS",
  F4: "F4_BACKTEST",
  F5: "F5_BLOTTER",
  F6: "F6_DATA",
  F7: "F7_LOGS",
  F8: "F8_SETTINGS",
  F9: "F9_BROKER",
  F10: "F10_SYSTEM",
  F11: "F11_ACCOUNT",
  F12: "F12_RESEARCH",
};

function App() {
  useDeploymentStream(); // RT-01: deployment/positions/pnl/orders → query caches
  const workspace = useTerminalStore((s) => s.workspace);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const setCommandOpen = useTerminalStore((s) => s.setCommandOpen);
  const killModalOpen = useTerminalStore((s) => s.killModalOpen);
  const setKillModalOpen = useTerminalStore((s) => s.setKillModalOpen);
  const railOpen = useTerminalStore((s) => s.railOpen);
  const setRailOpen = useTerminalStore((s) => s.setRailOpen);
  const killAll = useTerminalStore((s) => s.killAll);
  const killLayer2 = useTerminalStore((s) => s.killLayer2);
  const killLayer3 = useTerminalStore((s) => s.killLayer3);
  const refreshCore = useTerminalStore((s) => s.refreshCore);
  const syncEventsSince = useTerminalStore((s) => s.syncEventsSince);
  const pushTelemetryEvent = useTerminalStore((s) => s.pushTelemetryEvent);
  const setWsConnected = useTerminalStore((s) => s.setWsConnected);
  const reportClientError = useTerminalStore((s) => s.reportClientError);
  const [layer3ConfirmText, setLayer3ConfirmText] = useState("");

  useEffect(() => {
    refreshCore();
    syncEventsSince();
    const id = window.setInterval(() => {
      void refreshCore();
      void syncEventsSince();
    }, 5000);

    const closeTelem = connectTerminalWS(
      "/ws/telemetry",
      (msg) => {
        if (msg && typeof msg === "object" && "type" in msg) {
          pushTelemetryEvent(msg as TelemetryEvent);
        }
      },
      setWsConnected,
      (isReconnect) => {
        if (isReconnect) {
          syncEventsSince();
          refreshCore();
        }
      },
    );

    const onWindowError = (ev: ErrorEvent) => {
      reportClientError(ev.error || ev.message, "UI error");
    };
    const onUnhandledRejection = (ev: PromiseRejectionEvent) => {
      reportClientError(ev.reason, "Unhandled async error");
    };
    window.addEventListener("error", onWindowError);
    window.addEventListener("unhandledrejection", onUnhandledRejection);

    return () => {
      window.clearInterval(id);
      closeTelem();
      window.removeEventListener("error", onWindowError);
      window.removeEventListener("unhandledrejection", onUnhandledRejection);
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
      if (e.key === "?" && document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "TEXTAREA") {
        e.preventDefault();
        useTerminalStore.getState().setHelpOpen(true);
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
    <div className={`term-shell${railOpen ? " rail-open" : ""}`}>
      <Chrome />
      <SideRail />
      <div className="rail-scrim" onClick={() => setRailOpen(false)} />
      <main className="term-main">
        <ErrorBoundary key={workspace} label={workspace}>
          {workspace === "MONITOR" && <MonitorView />}
          {workspace === "F1_FLEET" && <FleetView />}
          {workspace === "F2_STRATEGY" && <StrategyTerminalView />}
          {workspace === "F3_INSTRUMENTS" && <InstrumentsView />}
          {workspace === "F4_BACKTEST" && <BacktestLabView />}
          {workspace === "F5_BLOTTER" && <BlotterRiskView />}
          {workspace === "F6_DATA" && <DataPipelineView />}
          {workspace === "F7_LOGS" && <LogsView />}
          {workspace === "F8_SETTINGS" && <SettingsView />}
          {workspace === "F9_BROKER" && <BrokerView />}
          {workspace === "F10_SYSTEM" && <SystemView />}
          {workspace === "F11_ACCOUNT" && <AccountView />}
          {workspace === "F12_RESEARCH" && <ResearchView />}
        </ErrorBoundary>
      </main>

      {/* Mobile workspace tab bar (visible <768px) */}
      <nav className="bottom-tabs">
        {WORKSPACES.map((w) => (
          <button
            key={w.id}
            className={workspace === w.id ? "active" : ""}
            onClick={() => setWorkspace(w.id)}
          >
            {w.fkey} {w.label}
          </button>
        ))}
      </nav>

      <StatusBar />

      <CommandPalette />
      <HelpOverlay />

      {killModalOpen && (
        <div className="modal-backdrop" onClick={() => { setKillModalOpen(false); setLayer3ConfirmText(""); }}>
          <div className="modal-box" style={{ maxWidth: 480, borderColor: "var(--neg)" }} onClick={(e) => e.stopPropagation()}>
            <div className="panel-head" style={{ color: "var(--neg)" }}>
              <span>EMERGENCY 3-LAYER KILL SWITCH</span>
            </div>
            <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="mono">
                <b>Layer 1 (Engine):</b> Engage the global kill switch — pause every deployment, square off INTRADAY positions, block start/resume until released on F5.
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button className="btn" onClick={() => setKillModalOpen(false)}>CANCEL</button>
                <button className="btn btn-amber" onClick={killLayer2}>LAYER 2 (DIRECT API FLATTEN)</button>
                <button className="btn btn-neg" onClick={killAll}>LAYER 1 KILL ALL</button>
              </div>
              <div style={{ borderTop: "1px solid var(--border)", paddingTop: 8, display: "flex", flexDirection: "column", gap: 6 }}>
                <div className="mono muted" style={{ fontSize: "var(--fs-chrome)" }}>
                  <b>Layer 3 (Dhan Account Kill Switch):</b> Disables Dhan trading for the entire day. Type <b>KILL</b> to unlock.
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  <input
                    className="input"
                    placeholder="Type KILL for Layer 3"
                    value={layer3ConfirmText}
                    onChange={(e) => setLayer3ConfirmText(e.target.value)}
                    style={{ flex: 1 }}
                  />
                  <button
                    className="btn btn-neg"
                    disabled={layer3ConfirmText.trim().toUpperCase() !== "KILL"}
                    onClick={async () => {
                      const txt = layer3ConfirmText.trim().toUpperCase();
                      setLayer3ConfirmText("");
                      await killLayer3(txt);
                    }}
                  >
                    ACTIVATE L3
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
