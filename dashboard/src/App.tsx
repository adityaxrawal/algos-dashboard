import { lazy, Suspense, useEffect, useState } from "react";
import { CommandPalette } from "./components/terminal/CommandPalette";
import { ErrorBoundary } from "./components/terminal/ErrorBoundary";
import { Chrome } from "./components/terminal/Chrome";
import { HelpOverlay } from "./components/terminal/HelpOverlay";
import { StatusBar } from "./components/terminal/StatusBar";
import { Loading } from "./components/ui/States";
import { useDeploymentStream } from "./hooks/useDeploymentStream";
import { useTerminalStore } from "./store/terminalStore";
import { keyToWorkspace } from "./nav";
import { MonitorView } from "./views/monitor/MonitorView";

const BacktestLabView = lazy(() => import("./views/BacktestLabView").then((m) => ({ default: m.BacktestLabView })));
const BlotterRiskView = lazy(() => import("./views/BlotterRiskView").then((m) => ({ default: m.BlotterRiskView })));
const BrokerView = lazy(() => import("./views/BrokerView").then((m) => ({ default: m.BrokerView })));
const DataPipelineView = lazy(() => import("./views/DataPipelineView").then((m) => ({ default: m.DataPipelineView })));
const AccountView = lazy(() => import("./views/AccountView").then((m) => ({ default: m.AccountView })));
const ResearchView = lazy(() => import("./views/research/ResearchView").then((m) => ({ default: m.ResearchView })));
const FleetView = lazy(() => import("./views/FleetView").then((m) => ({ default: m.FleetView })));
const InstrumentsView = lazy(() => import("./views/InstrumentsView").then((m) => ({ default: m.InstrumentsView })));
const LogsView = lazy(() => import("./views/LogsView").then((m) => ({ default: m.LogsView })));
const SettingsView = lazy(() => import("./views/SettingsView").then((m) => ({ default: m.SettingsView })));
const SystemView = lazy(() => import("./views/SystemView").then((m) => ({ default: m.SystemView })));
const StrategyTerminalView = lazy(() => import("./views/StrategyTerminalView").then((m) => ({ default: m.StrategyTerminalView })));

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
  const reportClientError = useTerminalStore((s) => s.reportClientError);
  const [layer3ConfirmText, setLayer3ConfirmText] = useState("");

  useEffect(() => {
    refreshCore();
    syncEventsSince();
    const id = window.setInterval(() => {
      void refreshCore();
      void syncEventsSince();
    }, 30_000);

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
      window.removeEventListener("error", onWindowError);
      window.removeEventListener("unhandledrejection", onUnhandledRejection);
    };
  }, [refreshCore, syncEventsSince, reportClientError]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && useTerminalStore.getState().killModalOpen) {
        setKillModalOpen(false);
        setLayer3ConfirmText("");
        return;
      }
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
  }, [setCommandOpen, setKillModalOpen, setWorkspace]);

  return (
    <div className="term-shell">
      <Chrome />
      <main className="term-main">
        <ErrorBoundary key={workspace} label={workspace}>
          <Suspense fallback={<Loading />}>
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
          </Suspense>
        </ErrorBoundary>
      </main>

      <StatusBar />

      <CommandPalette />
      <HelpOverlay />

      {killModalOpen && (
        <div
          className="modal-backdrop"
          role="presentation"
          onClick={(e) => { if (e.target === e.currentTarget) { setKillModalOpen(false); setLayer3ConfirmText(""); } }}
        >
          <div className="modal-box u-mw-480px u-bc-neg" role="dialog" aria-modal="true" aria-label="Emergency 3-Layer Kill Switch">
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
