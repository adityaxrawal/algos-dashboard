import type {
  AuditLogRowDTO,
  BacktestContext,
  BacktestDiagnostics,
  BacktestSummary,
  CapabilityCheckDTO,
  DataStoreRow,
  Deployment,
  DhanAccountSnapshot,
  DhanStatus,
  DurableEventDTO,
  HealthDTO,
  InstrumentSearchResponseDTO,
  JobRecord,
  JournalState,
  OrbReport,
  OutboxAlertDTO,
  PositionsResponse,
  PreflightReportDTO,
  PromotionResultDTO,
  ReconcileResultDTO,
  SanitizedSettingsDTO,
  StrategyBarsResponse,
  StrategyMode,
  StrategySpecDTO,
  TelemetryEvent,
  ValidationReport,
} from "../types/terminal";

const MUTATING = new Set(["POST", "PUT", "DELETE", "PATCH"]);
const DEFAULT_TIMEOUT_MS = 15_000;

export class ApiClientError extends Error {
  status: number;
  errorCode: string;
  requestId?: string;
  details?: Record<string, unknown>;

  constructor(
    message: string,
    opts: { status: number; errorCode: string; requestId?: string; details?: Record<string, unknown> },
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = opts.status;
    this.errorCode = opts.errorCode;
    this.requestId = opts.requestId;
    this.details = opts.details;
  }
}

export function formatError(err: unknown): string {
  if (err instanceof ApiClientError) {
    const code = err.errorCode ? `[${err.errorCode}] ` : "";
    const req = err.requestId ? ` (req:${err.requestId})` : "";
    return `${code}${err.message}${req}`;
  }
  return err instanceof Error ? err.message : String(err);
}

function authHeaders(init?: RequestInit): Record<string, string> {
  const token = import.meta.env.VITE_ALGO_API_TOKEN;
  if (!token || !MUTATING.has((init?.method ?? "GET").toUpperCase())) return {};
  // Backend accepts either header (api.py:59-78).
  return { "x-algo-token": token, Authorization: `Bearer ${token}` };
}

async function req<T>(url: string, init?: RequestInit & { timeoutMs?: number }): Promise<T> {
  const timeoutMs = init?.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const controller = new AbortController();
  const externalSignal = init?.signal;
  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);

  let res: Response;
  try {
    res = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        ...authHeaders(init),
        ...(init?.headers || {}),
      },
    });
  } catch (err) {
    const isAbort = err instanceof DOMException && err.name === "AbortError";
    throw new ApiClientError(
      isAbort ? `Request timed out after ${Math.round(timeoutMs / 1000)}s` : "Network error reaching API server",
      { status: 0, errorCode: isAbort ? "REQUEST_TIMEOUT" : "NETWORK_ERROR" },
    );
  } finally {
    window.clearTimeout(timer);
    if (externalSignal) externalSignal.removeEventListener("abort", onExternalAbort);
  }

  const reqIdHeader = res.headers.get("x-request-id") ?? undefined;
  if (!res.ok) {
    const text = await res.text();
    let message = text || `${res.status} ${res.statusText}`;
    let errorCode = `HTTP_${res.status}`;
    let requestId = reqIdHeader;
    let details: Record<string, unknown> | undefined;
    try {
      const parsed = JSON.parse(text) as Record<string, unknown>;
      if (typeof parsed.message === "string" && parsed.message) {
        message = parsed.message;
      } else if (typeof parsed.detail === "string" && parsed.detail) {
        message = parsed.detail;
      }
      if (typeof parsed.error_code === "string" && parsed.error_code) errorCode = parsed.error_code;
      if (typeof parsed.request_id === "string" && parsed.request_id) requestId = parsed.request_id;
      if (parsed.details && typeof parsed.details === "object") details = parsed.details as Record<string, unknown>;
    } catch {
      // non-JSON response
    }
    throw new ApiClientError(message, { status: res.status, errorCode, requestId, details });
  }

  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiClientError("Invalid JSON payload from API", {
      status: res.status,
      errorCode: "INVALID_RESPONSE",
      requestId: reqIdHeader,
    });
  }
}

export const api = {
  health: () => req<HealthDTO>("/api/health"),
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
  searchInstruments: (
    params: { q?: string; strategy?: string; segment?: string; mode?: "all" | "logical" | "contract"; limit?: number },
    signal?: AbortSignal,
  ) => {
    const p = new URLSearchParams();
    if (params.q) p.set("q", params.q);
    if (params.strategy) p.set("strategy", params.strategy);
    if (params.segment) p.set("segment", params.segment);
    if (params.mode) p.set("mode", params.mode);
    if (params.limit) p.set("limit", String(params.limit));
    return req<InstrumentSearchResponseDTO>(`/api/instruments/search?${p.toString()}`, { signal });
  },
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
    req<PreflightReportDTO>(`/api/ops/preflight?require_static_ip=${requireStaticIp}`),
  opsPromotion: (strategy: string, btExpectancy?: number) => {
    const p = new URLSearchParams();
    if (btExpectancy !== undefined) p.set("bt_expectancy", String(btExpectancy));
    const qs = p.toString();
    return req<PromotionResultDTO>(`/api/ops/promotion/${encodeURIComponent(strategy)}${qs ? `?${qs}` : ""}`);
  },
  opsBackup: () =>
    req<Record<string, unknown>>("/api/ops/backup", { method: "POST", body: JSON.stringify({ verify: true }) }),

  strategyBars: (strategy: string, symbol?: string, timeframe?: string, limit = 300, mode?: StrategyMode) => {
    const p = new URLSearchParams({ limit: String(limit) });
    if (symbol) p.set("symbol", symbol);
    if (timeframe) p.set("timeframe", timeframe);
    if (mode) p.set("mode", mode);
    return req<StrategyBarsResponse>(`/api/strategies/${strategy}/bars?${p.toString()}`);
  },

  journalState: (mode: "all" | "paper" | "live" = "all", limit = 250) =>
    req<JournalState>(`/api/journal/state?mode=${mode}&limit=${limit}`),
  positions: (mode: "all" | "paper" | "live" = "all") =>
    req<PositionsResponse>(`/api/positions?mode=${mode}`),

  backtests: () => req<string[]>("/api/backtests"),
  backtestContext: (strategy: string, timeframe?: string, mode?: StrategyMode, symbols?: string[]) => {
    const p = new URLSearchParams({ strategy });
    if (timeframe) p.set("timeframe", timeframe);
    if (mode) p.set("mode", mode);
    if (symbols && symbols.length > 0) p.set("symbols", symbols.join(","));
    return req<BacktestContext>(`/api/backtests/context?${p.toString()}`);
  },
  backtestSummary: (name: string) => req<BacktestSummary>(`/api/backtests/${encodeURIComponent(name)}/summary`),
  backtestEquity: (name: string) =>
    req<{ timestamp: string; equity: number }[]>(`/api/backtests/${encodeURIComponent(name)}/equity`),
  backtestTrades: (name: string) =>
    req<Record<string, unknown>[]>(`/api/backtests/${encodeURIComponent(name)}/trades`),
  backtestOrders: (name: string) =>
    req<Record<string, unknown>[]>(`/api/backtests/${encodeURIComponent(name)}/orders`),
  backtestFills: (name: string) =>
    req<Record<string, unknown>[]>(`/api/backtests/${encodeURIComponent(name)}/fills`),
  backtestDiagnostics: (name: string) =>
    req<BacktestDiagnostics>(`/api/backtests/${encodeURIComponent(name)}/diagnostics`),
  comparison: () => req<Record<string, unknown>[]>("/api/comparison"),
  validations: () => req<ValidationReport[]>("/api/validation"),
  orbRuns: (limit = 50) => req<(OrbReport & { name: string })[]>(`/api/orb/runs?limit=${limit}`),
  orbReport: (name: string) => req<OrbReport>(`/api/orb/runs/${encodeURIComponent(name)}/report`),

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
