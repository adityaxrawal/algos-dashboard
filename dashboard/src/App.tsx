import { useEffect, useState } from "react";
import { connectTerminalWS } from "./api/ws";
import { CommandPalette } from "./components/terminal/CommandPalette";
import { ErrorBoundary } from "./components/terminal/ErrorBoundary";
import { SideRail } from "./components/terminal/SideRail";
import { TopBar } from "./components/terminal/TopBar";
import { useTerminalStore } from "./store/terminalStore";
import type { TelemetryEvent, WorkspaceId } from "./types/terminal";
import { BacktestLabView } from "./views/BacktestLabView";
import { BlotterRiskView } from "./views/BlotterRiskView";
import { DataPipelineView } from "./views/DataPipelineView";
import { FleetView } from "./views/FleetView";
import { LogsView } from "./views/LogsView";
import { SettingsView } from "./views/SettingsView";
import { StrategyTerminalView } from "./views/StrategyTerminalView";

const FKEY_MAP: Record<string, WorkspaceId> = {
  F1: "F1_FLEET",
  F2: "F2_STRATEGY",
  F4: "F4_BACKTEST",
  F5: "F5_BLOTTER",
  F6: "F6_DATA",
  F7: "F7_LOGS",
  F8: "F8_SETTINGS",
};

/** Shared workspace list for the rail and the mobile bottom tab bar. */
export const WORKSPACES: { id: WorkspaceId; fkey: string; label: string }[] = [
  { id: "F1_FLEET", fkey: "F1", label: "FLEET" },
  { id: "F2_STRATEGY", fkey: "F2", label: "STRATEGY" },
  { id: "F4_BACKTEST", fkey: "F4", label: "BACKTEST" },
  { id: "F5_BLOTTER", fkey: "F5", label: "BLOTTER" },
  { id: "F6_DATA", fkey: "F6", label: "DATA" },
  { id: "F7_LOGS", fkey: "F7", label: "LOGS" },
  { id: "F8_SETTINGS", fkey: "F8", label: "SETTINGS" },
];

function App() {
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
  const refreshSpecs = useTerminalStore((s) => s.refreshSpecs);
  const refreshBacktests = useTerminalStore((s) => s.refreshBacktests);
  const syncEventsSince = useTerminalStore((s) => s.syncEventsSince);
  const pushTelemetryEvent = useTerminalStore((s) => s.pushTelemetryEvent);
  const setWsConnected = useTerminalStore((s) => s.setWsConnected);
  const toast = useTerminalStore((s) => s.toast);
  const apiError = useTerminalStore((s) => s.apiError);
  const reportClientError = useTerminalStore((s) => s.reportClientError);
  const wsConnected = useTerminalStore((s) => s.wsConnected);
  const jobs = useTerminalStore((s) => s.jobs);
  const [layer3ConfirmText, setLayer3ConfirmText] = useState("");

  // Real status-bar state only — no placeholder text.
  const activeJob = jobs.find((j) => j.status === "running" || j.status === "queued");
  const statusText = toast
    ? toast.text
    : apiError
    ? `API ERROR: ${apiError}`
    : activeJob
    ? `JOB ${activeJob.job_id} [${activeJob.kind}] ${activeJob.status.toUpperCase()} ${activeJob.progress}%`
    : wsConnected
    ? "READY · WS CONNECTED"
    : "READY · WS DISCONNECTED";
  const statusLevel = toast
    ? toast.level
    : apiError
    ? "err"
    : activeJob
    ? "info"
    : wsConnected
    ? "ok"
    : "info";

  useEffect(() => {
    refreshCore();
    refreshSpecs();
    refreshBacktests();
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
      () => {
        syncEventsSince();
        refreshCore();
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
      <TopBar />
      <SideRail />
      <div className="rail-scrim" onClick={() => setRailOpen(false)} />
      <main className="term-main">
        <ErrorBoundary key={workspace} label={workspace}>
          {workspace === "F1_FLEET" && <FleetView />}
          {workspace === "F2_STRATEGY" && <StrategyTerminalView />}
          {workspace === "F4_BACKTEST" && <BacktestLabView />}
          {workspace === "F5_BLOTTER" && <BlotterRiskView />}
          {workspace === "F6_DATA" && <DataPipelineView />}
          {workspace === "F7_LOGS" && <LogsView />}
          {workspace === "F8_SETTINGS" && <SettingsView />}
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

      <footer className="term-footer">
        <span>F1:FLEET · F2:STRATEGY · F4:BACKTEST · F5:BLOTTER · F6:DATA · F7:LOGS · F8:SETTINGS · ⌘K:COMMAND</span>
        <span
          className={statusLevel === "err" ? "neg" : statusLevel === "ok" ? "pos" : statusLevel === "info" ? "amber" : "muted"}
        >
          {statusText}
        </span>
      </footer>

      <CommandPalette />

      {killModalOpen && (
        <div className="modal-backdrop" onClick={() => { setKillModalOpen(false); setLayer3ConfirmText(""); }}>
          <div className="modal-box" style={{ maxWidth: 480, borderColor: "var(--neg)" }} onClick={(e) => e.stopPropagation()}>
            <div className="panel-head" style={{ color: "var(--neg)" }}>
              <span>EMERGENCY 3-LAYER KILL SWITCH</span>
            </div>
            <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="mono">
                <b>Layer 1 (Engine):</b> Engage risk kill switches, square off INTRADAY positions, halt all workers.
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
