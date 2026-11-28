import type {
  AuditLogRowDTO,
  BacktestContext,
  BacktestSummary,
  CapabilityCheckDTO,
  DataStoreRow,
  Deployment,
  DhanAccountSnapshot,
  DhanStatus,
  DurableEventDTO,
  JobRecord,
  JournalState,
  OutboxAlertDTO,
  PositionsResponse,
  ReconcileResultDTO,
  SanitizedSettingsDTO,
  StrategyBarsResponse,
  StrategyMode,
  StrategySpecDTO,
  TelemetryEvent,
  ValidationReport,
} from "../types/terminal";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    let detail = text;
    try {
      const parsed = JSON.parse(text);
      detail = parsed.detail || text;
    } catch {
      // ignore
    }
    throw new Error(detail || `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  deployments: () => req<Deployment[]>("/api/deployments"),
  updateDeploymentConfig: (strategy: string, mode: StrategyMode, patch: Record<string, unknown>) =>
    req(`/api/deployments/${strategy}/${mode}/config`, {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  startDeployment: (strategy: string, mode: StrategyMode, confirmLive = false, confirmText?: string) =>
    req(`/api/deployments/${strategy}/${mode}/start`, {
      method: "POST",
      body: JSON.stringify({ confirm_live: confirmLive, ...(confirmText ? { confirm_text: confirmText } : {}) }),
    }),
  stopDeployment: (strategy: string, mode: StrategyMode) =>
    req(`/api/deployments/${strategy}/${mode}/stop`, { method: "POST" }),
  pauseDeployment: (strategy: string, mode: StrategyMode) =>
    req(`/api/deployments/${strategy}/${mode}/pause`, { method: "POST" }),
  resumeDeployment: (strategy: string, mode: StrategyMode) =>
    req(`/api/deployments/${strategy}/${mode}/resume`, { method: "POST" }),
  squareOffDeployment: (strategy: string, mode: StrategyMode) =>
    req(`/api/deployments/${strategy}/${mode}/square-off`, { method: "POST" }),
  resetKillDeployment: (strategy: string, mode: StrategyMode) =>
    req(`/api/deployments/${strategy}/${mode}/reset-kill`, { method: "POST" }),
  killAll: () => req<{ status: string; affected: string[] }>("/api/deployments/kill-all", { method: "POST" }),
  triggerKillLayer2: () => req<Record<string, unknown>>("/api/kill-switch/layer2", { method: "POST" }),
  triggerKillLayer3: (confirmText: string) =>
    req<Record<string, unknown>>("/api/kill-switch/layer3", {
      method: "POST",
      body: JSON.stringify({ confirm_text: confirmText }),
    }),

  strategySpecs: () => req<Record<string, StrategySpecDTO>>("/api/strategies/specs"),
  checkCapability: (body: { strategy: string; instruments: Record<string, unknown>[]; timeframe?: string }) =>
    req<CapabilityCheckDTO>("/api/strategies/capability", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  backtestRuns: (strategy?: string, limit = 50) =>
    req<Record<string, unknown>[]>(
      `/api/backtests/runs?limit=${limit}${strategy ? `&strategy=${encodeURIComponent(strategy)}` : ""}`
    ),
  reconcileContractNote: (source: "journal" | "backtest", actualCharges: Record<string, number>, runId?: string) =>
    req<ReconcileResultDTO>("/api/reports/reconcile", {
      method: "POST",
      body: JSON.stringify({ source, actual_charges: actualCharges, ...(runId ? { run_id: runId } : {}) }),
    }),
  eventsSince: (afterId = 0, limit = 200) =>
    req<DurableEventDTO[]>(`/api/events?after_id=${afterId}&limit=${limit}`),
  alerts: (status?: string, limit = 50) =>
    req<OutboxAlertDTO[]>(`/api/alerts?limit=${limit}${status ? `&status=${encodeURIComponent(status)}` : ""}`),
  sendTestEmail: (recipient?: string) =>
    req<Record<string, unknown>>("/api/alerts/test-email", {
      method: "POST",
      body: JSON.stringify(recipient ? { recipient } : {}),
    }),
  settings: () => req<SanitizedSettingsDTO>("/api/settings"),
  auditLog: (limit = 100) => req<AuditLogRowDTO[]>(`/api/audit?limit=${limit}`),
  opsPreflight: (requireStaticIp = true) =>
    req<Record<string, unknown>>(`/api/ops/preflight?require_static_ip=${requireStaticIp}`),
  opsBackup: () =>
    req<Record<string, unknown>>("/api/ops/backup", { method: "POST", body: JSON.stringify({ verify: true }) }),

  strategyBars: (strategy: string, symbol?: string, timeframe?: string, limit = 300) => {
    const p = new URLSearchParams({ limit: String(limit) });
    if (symbol) p.set("symbol", symbol);
    if (timeframe) p.set("timeframe", timeframe);
    return req<StrategyBarsResponse>(`/api/strategies/${strategy}/bars?${p.toString()}`);
  },

  journalState: (mode: "all" | "paper" | "live" = "all", limit = 250) =>
    req<JournalState>(`/api/journal/state?mode=${mode}&limit=${limit}`),
  positions: (mode: "all" | "paper" | "live" = "all") =>
    req<PositionsResponse>(`/api/positions?mode=${mode}`),

  backtests: () => req<string[]>("/api/backtests"),
  backtestContext: (strategy: string, timeframe?: string) => {
    const p = new URLSearchParams({ strategy });
    if (timeframe) p.set("timeframe", timeframe);
    return req<BacktestContext>(`/api/backtests/context?${p.toString()}`);
  },
  backtestSummary: (name: string) => req<BacktestSummary>(`/api/backtests/${encodeURIComponent(name)}/summary`),
  backtestEquity: (name: string) =>
    req<{ timestamp: string; equity: number }[]>(`/api/backtests/${encodeURIComponent(name)}/equity`),
  backtestTrades: (name: string) =>
    req<Record<string, unknown>[]>(`/api/backtests/${encodeURIComponent(name)}/trades`),
  comparison: () => req<Record<string, unknown>[]>("/api/comparison"),
  validations: () => req<ValidationReport[]>("/api/validation"),

  jobs: () => req<JobRecord[]>("/api/jobs"),
  submitBacktest: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/backtest", { method: "POST", body: JSON.stringify(body) }),
  submitCompare: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/compare", { method: "POST", body: JSON.stringify(body) }),
  submitValidate: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/validate", { method: "POST", body: JSON.stringify(body) }),
  submitDataFetch: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/data/fetch", { method: "POST", body: JSON.stringify(body) }),
  submitStrategyDataFetch: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/data/fetch-strategy", { method: "POST", body: JSON.stringify(body) }),
  submitDemoPopulate: () => req<JobRecord>("/api/jobs/data/demo", { method: "POST" }),
  submitInstrumentsRefresh: (segment: string) =>
    req<JobRecord>("/api/jobs/data/instruments", { method: "POST", body: JSON.stringify({ segment }) }),

  dhanStatus: () => req<DhanStatus>("/api/dhan/status"),
  dhanAccount: () => req<DhanAccountSnapshot>("/api/dhan/account"),

  dataStore: () => req<DataStoreRow[]>("/api/data/store"),
  events: () => req<{ rows: Record<string, unknown>[]; raw: string }>("/api/data/events"),
  saveEvents: (raw: string) => req<{ status: string }>("/api/data/events", { method: "PUT", body: JSON.stringify({ raw }) }),
  logs: (worker = "all", limit = 200) =>
    req<TelemetryEvent[]>(`/api/logs?worker=${encodeURIComponent(worker)}&limit=${limit}`),
};
