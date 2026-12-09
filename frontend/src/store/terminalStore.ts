import { create } from "zustand";
import { api } from "../api/client";
import { formatError } from "../api/errors";
import { v1 } from "../api/v1";
import type { StreamFrame } from "../api/v1";
import { searchWithWorkspace, workspaceFromSearch } from "../nav";
import { loadDensity, nextDensity, saveDensity, type Density } from "../utils/density";
import type {
  DhanStatus,
  DurableEventDTO,
  HealthDTO,
  JobRecord,
  TelemetryEvent,
  WorkspaceId,
} from "../types/terminal";

/** Keep `?ws=` in step with the screen so a copied URL (or a reload) reopens the same screen; other filters are untouched. */
function syncWorkspaceToUrl(ws: WorkspaceId): void {
  if (typeof window === "undefined") return;
  const search = searchWithWorkspace(window.location.search, ws);
  window.history.replaceState(null, "", `${window.location.pathname}${search}${window.location.hash}`);
}

let _toastTimer: number | undefined;
let _refreshEpoch = 0;
let _syncInFlight: Promise<void> | null = null;
let _refreshFailStreak = 0;

/** A single failed poll is noise (a dropped packet, a 5 s DNS blip): only surface API ERROR after this many consecutive failures. */
const API_ERROR_AFTER_FAILS = 2;

/**
 * Keep the previous reference when a poll returns the same data, so subscribers don't re-render
 * (and tables don't rebuild) every 5 s just because `fetch` hands back a fresh object.
 */
export function keepIfSame<T>(prev: T, next: T): T {
  if (prev === next) return prev;
  try {
    return JSON.stringify(prev) === JSON.stringify(next) ? prev : next;
  } catch {
    return next;
  }
}

function pickSettled<T>(res: PromiseSettledResult<T>, prev: T): T {
  return res.status === "fulfilled" ? keepIfSame(prev, res.value) : prev;
}

function nextRefreshError(results: PromiseSettledResult<unknown>[], prevError: string | null): string | null {
  const errs = results
    .filter((r): r is PromiseRejectedResult => r.status === "rejected")
    .map((r) => formatError(r.reason));
  _refreshFailStreak = errs.length > 0 ? _refreshFailStreak + 1 : 0;
  if (_refreshFailStreak === 0) return null;
  if (_refreshFailStreak < API_ERROR_AFTER_FAILS) return prevError;
  return errs.length === 1 ? errs[0] : `${errs[0]} (+${errs.length - 1} more)`;
}

interface TerminalStore {
  workspace: WorkspaceId;
  deployDraft: { strategy_id: string; params: Record<string, unknown>; source_run_id?: string; config_hash?: string } | null;
  setDeployDraft: (draft: { strategy_id: string; params: Record<string, unknown>; source_run_id?: string; config_hash?: string } | null) => void;
  /** M30.3 "open in F4": a BT-01 config the Backtest Lab loads into its form once, then clears. */
  labDraft: { config: Record<string, unknown>; label: string } | null;
  setLabDraft: (draft: { config: Record<string, unknown>; label: string } | null) => void;
  commandOpen: boolean;
  helpOpen: boolean;
  density: Density;
  toggleDensity: () => void;
  killModalOpen: boolean;

  health: HealthDTO | null;
  dhanStatus: DhanStatus | null;
  /** Newest-first RT-01 `system` channel deltas (cap 50) + the highest seq seen on the shared stream. */
  systemEvents: StreamFrame[];
  streamSeq: number;
  /** Wall-clock ms of the last RT-01 frame (incl. heartbeats) — the footer's data age. */
  streamLastAt: number;
  jobs: JobRecord[];
  logs: TelemetryEvent[];
  durableEvents: DurableEventDTO[];
  lastEventId: number;
  toast: { text: string; level: "info" | "ok" | "err" } | null;
  apiError: string | null;
  wsConnected: boolean;
  /** RT-01 stream (deployment/positions/pnl/orders) connection state. */
  streamConnected: boolean;

  setWorkspace: (ws: WorkspaceId) => void;
  /** Fleet reads this once on mount/change to open that deployment's detail. */
  focusDeploymentId: string | null;
  focusDeployment: (id: string) => void;
  clearFocusDeployment: () => void;
  setCommandOpen: (v: boolean) => void;
  setHelpOpen: (v: boolean) => void;
  setKillModalOpen: (v: boolean) => void;
  setWsConnected: (v: boolean) => void;
  setStreamConnected: (v: boolean) => void;
  pushSystemEvent: (f: StreamFrame) => void;
  setStreamSeq: (n: number) => void;
  showToast: (text: string, level?: "info" | "ok" | "err") => void;
  reportClientError: (err: unknown, context?: string) => void;

  refreshCore: () => Promise<void>;
  syncEventsSince: () => Promise<void>;
  pushTelemetryEvent: (ev: TelemetryEvent) => void;

  killAll: () => Promise<void>;
  killLayer2: () => Promise<void>;
  killLayer3: (confirmText: string) => Promise<void>;
}

export const useTerminalStore = create<TerminalStore>((set, get) => ({
  workspace: workspaceFromSearch(typeof window === "undefined" ? "" : window.location.search) ?? "MONITOR",
  focusDeploymentId: null,
  deployDraft: null,
  setDeployDraft: (deployDraft) => set({ deployDraft }),
  labDraft: null,
  setLabDraft: (labDraft) => set({ labDraft }),
  commandOpen: false,
  helpOpen: false,
  density: loadDensity(),
  toggleDensity: () =>
    set((s) => {
      const density = nextDensity(s.density);
      saveDensity(density);
      return { density };
    }),
  killModalOpen: false,

  health: null,
  dhanStatus: null,
  systemEvents: [],
  streamSeq: 0,
  streamLastAt: 0,
  jobs: [],
  logs: [],
  durableEvents: [],
  lastEventId: 0,
  toast: null,
  apiError: null,
  wsConnected: false,
  streamConnected: false,

  setWorkspace: (workspace) => {
    syncWorkspaceToUrl(workspace);
    set({ workspace });
  },
  focusDeployment: (id) => {
    syncWorkspaceToUrl("F1_FLEET");
    set({ workspace: "F1_FLEET", focusDeploymentId: id });
  },
  clearFocusDeployment: () => set({ focusDeploymentId: null }),
  setCommandOpen: (commandOpen) => set({ commandOpen }),
  setHelpOpen: (helpOpen) => set({ helpOpen }),
  setKillModalOpen: (killModalOpen) => set({ killModalOpen }),
  setWsConnected: (wsConnected) => set({ wsConnected }),
  setStreamConnected: (streamConnected) => set({ streamConnected }),
  pushSystemEvent: (f) => set((st) => ({ systemEvents: [f, ...st.systemEvents].slice(0, 50) })),
  setStreamSeq: (streamSeq) => set({ streamSeq, streamLastAt: Date.now() }),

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
    const [health, dhan, jobs, logs] = await Promise.allSettled([
      api.health(),
      api.dhanStatus(),
      api.jobs(),
      api.logs("all", 200),
    ]);
    // Discard stale out-of-order responses if a newer refreshCore() started after us
    if (epoch !== _refreshEpoch) return;
    const apiError = nextRefreshError([health, dhan, jobs, logs], get().apiError);
    const st = get();
    set({
      health: pickSettled(health, st.health),
      dhanStatus: pickSettled(dhan, st.dhanStatus),
      jobs: pickSettled(jobs, st.jobs),
      logs: pickSettled(logs, st.logs),
      apiError,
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

  killAll: async () => {
    // Layer 1 = the global kill switch (RSK-03): pauses every deployment, flattens intraday
    // positions, blocks start/resume until released from the Risk panel (F5).
    await runKillAction(
      get,
      set,
      () => v1.engageKillSwitch("operator: KILL ALL from the emergency modal"),
      "KILL SWITCH ENGAGED — all deployments paused (release it on F5)",
    );
  },

  killLayer2: async () => {
    await runKillAction(
      get,
      set,
      () => api.triggerKillLayer2(),
      "Layer 2 Direct Broker Order Cancel & Position Exit executed",
    );
  },

  killLayer3: async (confirmText: string) => {
    await runKillAction(
      get,
      set,
      () => api.triggerKillLayer3(confirmText),
      "Layer 3 Dhan Account Kill Switch ACTIVATED",
    );
  },
}));

async function runKillAction(
  get: () => TerminalStore,
  set: (partial: Partial<TerminalStore>) => void,
  fn: () => Promise<unknown>,
  successMsg: string,
) {
  try {
    await fn();
    get().showToast(successMsg, "err");
    set({ killModalOpen: false });
    await get().refreshCore();
  } catch (err) {
    get().showToast(err instanceof Error ? err.message : String(err), "err");
  }
}
