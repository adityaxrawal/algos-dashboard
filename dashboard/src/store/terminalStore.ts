import { create } from "zustand";
import { api, formatError } from "../api/client";
import type {
  BacktestSummary,
  Deployment,
  DhanStatus,
  DurableEventDTO,
  HealthDTO,
  JobRecord,
  JournalState,
  PositionsResponse,
  StrategyMode,
  StrategySpecDTO,
  StrategyTabMode,
  TelemetryEvent,
  ValidationReport,
  WorkspaceId,
} from "../types/terminal";

let _toastTimer: number | undefined;
let _refreshEpoch = 0;
let _backtestEpoch = 0;
let _syncInFlight: Promise<void> | null = null;

interface TerminalStore {
  workspace: WorkspaceId;
  selectedStrategy: string;
  selectedModeTab: StrategyTabMode;
  commandOpen: boolean;
  killModalOpen: boolean;
  railOpen: boolean;

  deployments: Deployment[];
  strategySpecs: Record<string, StrategySpecDTO>;
  health: HealthDTO | null;
  paperJournal: JournalState | null;
  liveJournal: JournalState | null;
  positions: PositionsResponse | null;
  dhanStatus: DhanStatus | null;
  backtestNames: string[];
  backtestSummaries: Record<string, BacktestSummary>;
  validations: ValidationReport[];
  comparison: Record<string, unknown>[];
  jobs: JobRecord[];
  logs: TelemetryEvent[];
  durableEvents: DurableEventDTO[];
  lastEventId: number;
  toast: { text: string; level: "info" | "ok" | "err" } | null;
  apiError: string | null;
  wsConnected: boolean;

  setWorkspace: (ws: WorkspaceId) => void;
  setSelectedStrategy: (s: string, modeTab?: StrategyTabMode) => void;
  setSelectedModeTab: (m: StrategyTabMode) => void;
  setCommandOpen: (v: boolean) => void;
  setKillModalOpen: (v: boolean) => void;
  setRailOpen: (v: boolean) => void;
  setWsConnected: (v: boolean) => void;
  showToast: (text: string, level?: "info" | "ok" | "err") => void;
  reportClientError: (err: unknown, context?: string) => void;

  refreshCore: () => Promise<void>;
  refreshSpecs: () => Promise<void>;
  refreshBacktests: () => Promise<void>;
  syncEventsSince: () => Promise<void>;
  pushTelemetryEvent: (ev: TelemetryEvent) => void;

  controlWorker: (
    strategy: string,
    mode: StrategyMode,
    action: "start" | "stop" | "pause" | "resume" | "square-off" | "reset-kill",
    confirmLive?: boolean,
    confirmText?: string
  ) => Promise<void>;
  killAll: () => Promise<void>;
  killLayer2: () => Promise<void>;
  killLayer3: (confirmText: string) => Promise<void>;
}

export const useTerminalStore = create<TerminalStore>((set, get) => ({
  workspace: "F1_FLEET",
  selectedStrategy: "s2-vwap",
  selectedModeTab: "paper",
  commandOpen: false,
  killModalOpen: false,
  railOpen: false,

  deployments: [],
  strategySpecs: {},
  health: null,
  paperJournal: null,
  liveJournal: null,
  positions: null,
  dhanStatus: null,
  backtestNames: [],
  backtestSummaries: {},
  validations: [],
  comparison: [],
  jobs: [],
  logs: [],
  durableEvents: [],
  lastEventId: 0,
  toast: null,
  apiError: null,
  wsConnected: false,

  setWorkspace: (workspace) => set({ workspace, railOpen: false }),
  setSelectedStrategy: (selectedStrategy, modeTab) =>
    set((st) => ({
      selectedStrategy,
      selectedModeTab: modeTab ?? st.selectedModeTab,
    })),
  setSelectedModeTab: (selectedModeTab) => set({ selectedModeTab }),
  setCommandOpen: (commandOpen) => set({ commandOpen }),
  setKillModalOpen: (killModalOpen) => set({ killModalOpen }),
  setRailOpen: (railOpen) => set({ railOpen }),
  setWsConnected: (wsConnected) => set({ wsConnected }),

  showToast: (text, level = "info") => {
    if (_toastTimer !== undefined) {
      window.clearTimeout(_toastTimer);
    }
    set({ toast: { text, level } });
    _toastTimer = window.setTimeout(() => {
      _toastTimer = undefined;
      if (get().toast?.text === text) set({ toast: null });
    }, 4000);
  },

  reportClientError: (err, context) => {
    const formatted = formatError(err);
    const msg = context ? `${context}: ${formatted}` : formatted;
    set({ apiError: msg });
    get().showToast(msg, "err");
  },

  refreshCore: async () => {
    const epoch = ++_refreshEpoch;
    const [deps, health, paperJ, liveJ, pos, dhan, jobs, logs] = await Promise.allSettled([
      api.deployments(),
      api.health(),
      api.journalState("paper", 250),
      api.journalState("live", 250),
      api.positions("all"),
      api.dhanStatus(),
      api.jobs(),
      api.logs("all", 200),
    ]);
    // Discard stale out-of-order responses if a newer refreshCore() started after us
    if (epoch !== _refreshEpoch) return;
    const results = [deps, health, paperJ, liveJ, pos, dhan, jobs, logs];
    const errs = results
      .filter((r): r is PromiseRejectedResult => r.status === "rejected")
      .map((r) => formatError(r.reason));
    const apiError = errs.length > 0 ? (errs.length === 1 ? errs[0] : `${errs[0]} (+${errs.length - 1} more)`) : null;
    set({
      deployments: deps.status === "fulfilled" ? deps.value : get().deployments,
      health: health.status === "fulfilled" ? health.value : get().health,
      paperJournal: paperJ.status === "fulfilled" ? paperJ.value : get().paperJournal,
      liveJournal: liveJ.status === "fulfilled" ? liveJ.value : get().liveJournal,
      positions: pos.status === "fulfilled" ? pos.value : get().positions,
      dhanStatus: dhan.status === "fulfilled" ? dhan.value : get().dhanStatus,
      jobs: jobs.status === "fulfilled" ? jobs.value : get().jobs,
      logs: logs.status === "fulfilled" ? logs.value : get().logs,
      apiError,
    });
  },

  refreshSpecs: async () => {
    try {
      const specs = await api.strategySpecs();
      set({ strategySpecs: specs });
    } catch {
      // specs are presentation metadata; a failure leaves the last known set
    }
  },

  refreshBacktests: async () => {
    const epoch = ++_backtestEpoch;
    const [namesRes, valRes, cmpRes] = await Promise.allSettled([
      api.backtests(),
      api.validations(),
      api.comparison(),
    ]);
    if (epoch !== _backtestEpoch) return;
    const names = namesRes.status === "fulfilled" ? namesRes.value : get().backtestNames;
    const summaries: Record<string, BacktestSummary> = { ...get().backtestSummaries };
    await Promise.allSettled(
      names.slice(-12).map(async (n) => {
        if (!summaries[n]) {
          try {
            summaries[n] = await api.backtestSummary(n);
          } catch {
            // ignore missing summary
          }
        }
      })
    );
    if (epoch !== _backtestEpoch) return;
    set({
      backtestNames: names,
      backtestSummaries: summaries,
      validations: valRes.status === "fulfilled" ? valRes.value : get().validations,
      comparison: cmpRes.status === "fulfilled" ? cmpRes.value : get().comparison,
    });
  },

  syncEventsSince: async () => {
    if (_syncInFlight) return _syncInFlight;
    _syncInFlight = (async () => {
      try {
        const afterId = get().lastEventId;
        const incoming = await api.eventsSince(afterId, 200);
        if (incoming.length > 0) {
          set((st) => {
            const seen = new Set(st.durableEvents.map((e) => e.event_id));
            const uniqueNew = incoming.filter((e) => !seen.has(e.event_id));
            const maxId = incoming.reduce((acc, e) => Math.max(acc, e.event_id), st.lastEventId);
            return {
              durableEvents: uniqueNew.length > 0 ? [...st.durableEvents, ...uniqueNew].slice(-300) : st.durableEvents,
              lastEventId: maxId,
            };
          });
        }
      } catch {
        // ignore if DB not yet initialized
      } finally {
        _syncInFlight = null;
      }
    })();
    return _syncInFlight;
  },

  pushTelemetryEvent: (ev) =>
    set((st) => {
      const nextLogs =
        ev.type === "heartbeat" ? st.logs : [...st.logs.slice(-299), ev];
      let nextJobs = st.jobs;
      if (ev.type === "job" && ev.data?.job_id) {
        const j = ev.data as unknown as JobRecord;
        const idx = st.jobs.findIndex((x) => x.job_id === j.job_id);
        nextJobs = idx >= 0 ? st.jobs.map((x, i) => (i === idx ? j : x)) : [j, ...st.jobs];
      }
      return { logs: nextLogs, jobs: nextJobs };
    }),

  controlWorker: async (strategy, mode, action, confirmLive = false, confirmText) => {
    try {
      if (action === "start") await api.startDeployment(strategy, mode, confirmLive, confirmText);
      else if (action === "stop") await api.stopDeployment(strategy, mode);
      else if (action === "pause") await api.pauseDeployment(strategy, mode);
      else if (action === "resume") await api.resumeDeployment(strategy, mode);
      else if (action === "square-off") await api.squareOffDeployment(strategy, mode);
      else if (action === "reset-kill") await api.resetKillDeployment(strategy, mode);
      get().showToast(`${strategy} [${mode.toUpperCase()}]: ${action} OK`, "ok");
      await get().refreshCore();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : String(err), "err");
    }
  },

  killAll: async () => {
    try {
      const res = await api.killAll();
      get().showToast(`KILL ALL Layer 1 executed (${res.affected.length} workers halted)`, "err");
      set({ killModalOpen: false });
      await get().refreshCore();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : String(err), "err");
    }
  },

  killLayer2: async () => {
    try {
      await api.triggerKillLayer2();
      get().showToast("Layer 2 Direct Broker Order Cancel & Position Exit executed", "err");
      set({ killModalOpen: false });
      await get().refreshCore();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : String(err), "err");
    }
  },

  killLayer3: async (confirmText: string) => {
    try {
      await api.triggerKillLayer3(confirmText);
      get().showToast("Layer 3 Dhan Account Kill Switch ACTIVATED", "err");
      set({ killModalOpen: false });
      await get().refreshCore();
    } catch (err) {
      get().showToast(err instanceof Error ? err.message : String(err), "err");
    }
  },
}));
