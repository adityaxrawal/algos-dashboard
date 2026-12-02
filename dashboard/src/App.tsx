import { useEffect, useState } from "react";
import { connectTerminalWS } from "./api/ws";
import { CommandPalette } from "./components/terminal/CommandPalette";
import { ErrorBoundary } from "./components/terminal/ErrorBoundary";
import { Chrome } from "./components/terminal/Chrome";
import { HelpOverlay } from "./components/terminal/HelpOverlay";
import { StatusBar } from "./components/terminal/StatusBar";
import { useDeploymentStream } from "./hooks/useDeploymentStream";
import { useTerminalStore } from "./store/terminalStore";
import { keyToWorkspace } from "./nav";
import type { TelemetryEvent } from "./types/terminal";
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

function App() {
  useDeploymentStream(); // RT-01: deployment/positions/pnl/orders → query caches
  const density = useTerminalStore((s) => s.density);
  useEffect(() => {
    document.documentElement.dataset.density = density;
  }, [density]);
  const workspace = useTerminalStore((s) => s.workspace);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const setCommandOpen = useTerminalStore((s) => s.setCommandOpen);
  const killModalOpen = useTerminalStore((s) => s.killModalOpen);
  const setKillModalOpen = useTerminalStore((s) => s.setKillModalOpen);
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
      const target = keyToWorkspace(e.key);
      if (target) {
        e.preventDefault();
        setWorkspace(target);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="term-shell">
      <Chrome />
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

      <StatusBar />

      <CommandPalette />
      <HelpOverlay />

      {killModalOpen && (
        <div className="modal-backdrop" onClick={() => { setKillModalOpen(false); setLayer3ConfirmText(""); }}>
          <div className="modal-box u-mw-480px u-bc-neg" onClick={(e) => e.stopPropagation()}>
            <div className="panel-head u-c-neg">
              <span>EMERGENCY 3-LAYER KILL SWITCH</span>
            </div>
            <div className="panel-body u-d-flex u-fd-column u-gap-10px">
              <div className="mono">
                <b>Layer 1 (Engine):</b> Engage the global kill switch — pause every deployment, square off INTRADAY positions, block start/resume until released on F5.
              </div>
              <div className="u-d-flex u-jc-flex-end u-gap-8px">
                <button className="btn" onClick={() => setKillModalOpen(false)}>CANCEL</button>
                <button className="btn btn-amber" onClick={killLayer2}>LAYER 2 (DIRECT API FLATTEN)</button>
                <button className="btn btn-neg" onClick={killAll}>LAYER 1 KILL ALL</button>
              </div>
              <div className="u-bt-1px-solid-border u-pt-8px u-d-flex u-fd-column u-gap-6px">
                <div className="mono muted u-fs-chrome">
                  <b>Layer 3 (Dhan Account Kill Switch):</b> Disables Dhan trading for the entire day. Type <b>KILL</b> to unlock.
                </div>
                <div className="u-d-flex u-gap-6px">
                  <input
                    className="input u-flex-1"
                    placeholder="Type KILL for Layer 3"
                    value={layer3ConfirmText}
                    onChange={(e) => setLayer3ConfirmText(e.target.value)}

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
