import { lazy, Suspense, useEffect, useState } from "react";
import { CommandPalette } from "./components/terminal/CommandPalette";
import { ErrorBoundary } from "./components/terminal/ErrorBoundary";
import { Chrome } from "./components/terminal/Chrome";
import { HelpOverlay } from "./components/terminal/HelpOverlay";
import { StatusBar } from "./components/terminal/StatusBar";
import { ModalDialog } from "./components/ui/ModalDialog";
import { Loading } from "./components/ui/States";
import { useDeploymentStream } from "./hooks/useDeploymentStream";
import { useTerminalStore } from "./store/terminalStore";
import { keyToWorkspace } from "./nav";
import type { WorkspaceId } from "./types/terminal";
import { MonitorView } from "./views/monitor/MonitorView";

const BacktestLabView = lazy(() => import("./views/BacktestLabView").then((m) => ({ default: m.BacktestLabView })));
const BlotterRiskView = lazy(() => import("./views/BlotterRiskView").then((m) => ({ default: m.BlotterRiskView })));
const BrokerView = lazy(() => import("./views/BrokerView").then((m) => ({ default: m.BrokerView })));
const DataPipelineView = lazy(() => import("./views/DataPipelineView").then((m) => ({ default: m.DataPipelineView })));
const AccountView = lazy(() => import("./views/AccountView").then((m) => ({ default: m.AccountView })));
const LibraryView = lazy(() => import("./views/library/LibraryView").then((m) => ({ default: m.LibraryView })));
const ResearchView = lazy(() => import("./views/research/ResearchView").then((m) => ({ default: m.ResearchView })));
const FleetView = lazy(() => import("./views/FleetView").then((m) => ({ default: m.FleetView })));
const InstrumentsView = lazy(() => import("./views/InstrumentsView").then((m) => ({ default: m.InstrumentsView })));
const LogsView = lazy(() => import("./views/LogsView").then((m) => ({ default: m.LogsView })));
const SettingsView = lazy(() => import("./views/SettingsView").then((m) => ({ default: m.SettingsView })));
const SystemView = lazy(() => import("./views/SystemView").then((m) => ({ default: m.SystemView })));
const StrategyTerminalView = lazy(() => import("./views/StrategyTerminalView").then((m) => ({ default: m.StrategyTerminalView })));

const WORKSPACE_VIEWS: Record<WorkspaceId, React.ComponentType> = {
  MONITOR: MonitorView,
  F1_FLEET: FleetView,
  F2_STRATEGY: StrategyTerminalView,
  F3_INSTRUMENTS: InstrumentsView,
  F4_BACKTEST: BacktestLabView,
  F5_BLOTTER: BlotterRiskView,
  F6_DATA: DataPipelineView,
  F7_LOGS: LogsView,
  F8_SETTINGS: SettingsView,
  F9_BROKER: BrokerView,
  F10_SYSTEM: SystemView,
  F11_ACCOUNT: AccountView,
  F12_RESEARCH: ResearchView,
  F13_LIBRARY: LibraryView,
};

interface ShortcutActions {
  setCommandOpen: (v: boolean) => void;
  setKillModalOpen: (v: boolean) => void;
  setWorkspace: (ws: WorkspaceId) => void;
  clearLayer3: () => void;
}

function isTypingElement(): boolean {
  const tag = document.activeElement?.tagName;
  return tag === "INPUT" || tag === "TEXTAREA";
}

function handleCommandOrHelpKey(e: KeyboardEvent, actions: ShortcutActions): boolean {
  if (isTypingElement()) return false;
  if (e.key === "/") {
    e.preventDefault();
    actions.setCommandOpen(true);
    return true;
  }
  if (e.key === "?") {
    e.preventDefault();
    useTerminalStore.getState().setHelpOpen(true);
    return true;
  }
  return false;
}

function isPaletteKey(e: KeyboardEvent): boolean {
  return (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k";
}

function handleEscapeOrPalette(e: KeyboardEvent, actions: ShortcutActions): boolean {
  if (e.key === "Escape" && useTerminalStore.getState().killModalOpen) {
    actions.setKillModalOpen(false);
    actions.clearLayer3();
    return true;
  }
  if (isPaletteKey(e)) {
    e.preventDefault();
    actions.setCommandOpen(true);
    return true;
  }
  return false;
}

function handleGlobalShortcut(e: KeyboardEvent, actions: ShortcutActions) {
  if (handleEscapeOrPalette(e, actions) || handleCommandOrHelpKey(e, actions)) return;
  const target = keyToWorkspace(e.key);
  if (target) {
    e.preventDefault();
    actions.setWorkspace(target);
  }
}

function KillSwitchModal({
  layer3ConfirmText,
  setLayer3ConfirmText,
  onClose,
  onKillAll,
  onKillLayer2,
  onKillLayer3,
}: {
  layer3ConfirmText: string;
  setLayer3ConfirmText: (v: string) => void;
  onClose: () => void;
  onKillAll: () => void;
  onKillLayer2: () => void;
  onKillLayer3: (txt: string) => Promise<void>;
}) {
  return (
    <ModalDialog ariaLabel="Emergency 3-Layer Kill Switch" onClose={onClose} className="u-mw-480px u-bc-neg">
        <div className="panel-head u-c-neg">
          <span>EMERGENCY 3-LAYER KILL SWITCH</span>
        </div>
        <div className="panel-body u-d-flex u-fd-column u-gap-10px">
          <div className="mono">
            <b>Layer 1 (Engine):</b> Engage the global kill switch — pause every deployment, square off INTRADAY positions, block start/resume until released on F5.
          </div>
          <div className="u-d-flex u-jc-flex-end u-gap-8px">
            <button className="btn" onClick={onClose}>CANCEL</button>
            <button className="btn btn-amber" onClick={onKillLayer2}>LAYER 2 (DIRECT API FLATTEN)</button>
            <button className="btn btn-neg" onClick={onKillAll}>LAYER 1 KILL ALL</button>
          </div>
          <div className="u-bt-1px-solid-border u-pt-8px u-d-flex u-fd-column u-gap-6px">
            <div className="mono muted u-fs-chrome">
              <b>Layer 3 (Dhan Account Kill Switch):</b> Disables Dhan trading for the entire day. Type <b>KILL</b> to unlock.
            </div>
            <label className="mono muted u-fs-chrome" htmlFor="kill-layer3-confirm">LAYER 3 CONFIRMATION</label>
            <div className="u-d-flex u-gap-6px">
              <input
                id="kill-layer3-confirm"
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
                  await onKillLayer3(txt);
                }}
              >
                ACTIVATE L3
              </button>
            </div>
          </div>
        </div>
    </ModalDialog>
  );
}

function useAppLifecycle() {
  const density = useTerminalStore((s) => s.density);
  const refreshCore = useTerminalStore((s) => s.refreshCore);
  const syncEventsSince = useTerminalStore((s) => s.syncEventsSince);
  const reportClientError = useTerminalStore((s) => s.reportClientError);

  useEffect(() => {
    document.documentElement.dataset.density = density;
  }, [density]);

  useEffect(() => {
    refreshCore();
    syncEventsSince();
    const id = window.setInterval(() => {
      void refreshCore();
      void syncEventsSince();
    }, 30_000);
    const onWindowError = (ev: ErrorEvent) => reportClientError(ev.error || ev.message, "UI error");
    const onUnhandledRejection = (ev: PromiseRejectionEvent) => reportClientError(ev.reason, "Unhandled async error");
    window.addEventListener("error", onWindowError);
    window.addEventListener("unhandledrejection", onUnhandledRejection);
    return () => {
      window.clearInterval(id);
      window.removeEventListener("error", onWindowError);
      window.removeEventListener("unhandledrejection", onUnhandledRejection);
    };
  }, [refreshCore, syncEventsSince, reportClientError]);
}

function App() {
  useDeploymentStream(); // RT-01: deployment/positions/pnl/orders → query caches
  useAppLifecycle();
  const workspace = useTerminalStore((s) => s.workspace);
  const setWorkspace = useTerminalStore((s) => s.setWorkspace);
  const setCommandOpen = useTerminalStore((s) => s.setCommandOpen);
  const killModalOpen = useTerminalStore((s) => s.killModalOpen);
  const setKillModalOpen = useTerminalStore((s) => s.setKillModalOpen);
  const killAll = useTerminalStore((s) => s.killAll);
  const killLayer2 = useTerminalStore((s) => s.killLayer2);
  const killLayer3 = useTerminalStore((s) => s.killLayer3);
  const [layer3ConfirmText, setLayer3ConfirmText] = useState("");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) =>
      handleGlobalShortcut(e, {
        setCommandOpen,
        setKillModalOpen,
        setWorkspace,
        clearLayer3: () => setLayer3ConfirmText(""),
      });
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setCommandOpen, setKillModalOpen, setWorkspace]);

  const ActiveView = WORKSPACE_VIEWS[workspace];
  const closeKillModal = () => { setKillModalOpen(false); setLayer3ConfirmText(""); };

  return (
    <div className="term-shell">
      <Chrome />
      <main className="term-main">
        <ErrorBoundary key={workspace} label={workspace}>
          <Suspense fallback={<Loading />}>
            <ActiveView />
          </Suspense>
        </ErrorBoundary>
      </main>
      <StatusBar />
      <CommandPalette />
      <HelpOverlay />
      {killModalOpen && (
        <KillSwitchModal
          layer3ConfirmText={layer3ConfirmText}
          setLayer3ConfirmText={setLayer3ConfirmText}
          onClose={closeKillModal}
          onKillAll={killAll}
          onKillLayer2={killLayer2}
          onKillLayer3={killLayer3}
        />
      )}
    </div>
  );
}

export default App;
