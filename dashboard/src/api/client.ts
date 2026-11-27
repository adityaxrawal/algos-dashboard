import type {
  BacktestSummary,
  DataStoreRow,
  Deployment,
  DhanAccountSnapshot,
  DhanStatus,
  JobRecord,
  JournalState,
  MarketQuote,
  OptionChainResponse,
  PositionsResponse,
  StrategyBarsResponse,
  StrategyMode,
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
  health: () => req<{ status: string }>("/api/health"),
  deployments: () => req<Deployment[]>("/api/deployments"),
  updateDeploymentConfig: (strategy: string, mode: StrategyMode, patch: Record<string, unknown>) =>
    req(`/api/deployments/${strategy}/${mode}/config`, {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  startDeployment: (strategy: string, mode: StrategyMode, confirmLive = false) =>
    req(`/api/deployments/${strategy}/${mode}/start`, {
      method: "POST",
      body: JSON.stringify({ confirm_live: confirmLive }),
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

  strategyBars: (strategy: string, symbol?: string, timeframe?: string, limit = 300) => {
    const p = new URLSearchParams({ limit: String(limit) });
    if (symbol) p.set("symbol", symbol);
    if (timeframe) p.set("timeframe", timeframe);
    return req<StrategyBarsResponse>(`/api/strategies/${strategy}/bars?${p.toString()}`);
  },
  strategyTelemetry: (strategy: string, mode: StrategyMode) =>
    req<Record<string, unknown>>(`/api/strategies/${strategy}/${mode}/telemetry`),

  journalState: (mode: "all" | "paper" | "live" = "all", limit = 250) =>
    req<JournalState>(`/api/journal/state?mode=${mode}&limit=${limit}`),
  positions: (mode: "all" | "paper" | "live" = "all") =>
    req<PositionsResponse>(`/api/positions?mode=${mode}`),

  backtests: () => req<string[]>("/api/backtests"),
  backtestSummary: (name: string) => req<BacktestSummary>(`/api/backtests/${encodeURIComponent(name)}/summary`),
  backtestEquity: (name: string) =>
    req<{ timestamp: string; equity: number }[]>(`/api/backtests/${encodeURIComponent(name)}/equity`),
  backtestTrades: (name: string) =>
    req<Record<string, unknown>[]>(`/api/backtests/${encodeURIComponent(name)}/trades`),
  comparison: () => req<Record<string, unknown>[]>("/api/comparison"),
  validations: () => req<ValidationReport[]>("/api/validation"),

  jobs: () => req<JobRecord[]>("/api/jobs"),
  job: (id: string) => req<JobRecord>(`/api/jobs/${id}`),
  submitBacktest: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/backtest", { method: "POST", body: JSON.stringify(body) }),
  submitCompare: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/compare", { method: "POST", body: JSON.stringify(body) }),
  submitValidate: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/validate", { method: "POST", body: JSON.stringify(body) }),
  submitDataFetch: (body: Record<string, unknown>) =>
    req<JobRecord>("/api/jobs/data/fetch", { method: "POST", body: JSON.stringify(body) }),
  submitInstrumentsRefresh: (segment: string) =>
    req<JobRecord>("/api/jobs/data/instruments", { method: "POST", body: JSON.stringify({ segment }) }),

  dhanStatus: () => req<DhanStatus>("/api/dhan/status"),
  dhanAccount: () => req<DhanAccountSnapshot>("/api/dhan/account"),
  dhanQuotes: (symbols?: string[]) => {
    const q = symbols && symbols.length ? `?symbols=${encodeURIComponent(symbols.join(","))}` : "";
    return req<{ connected: boolean; error: string | null; quotes: MarketQuote[] }>(`/api/dhan/quote${q}`);
  },
  dhanOptionChain: (underlying: string, expiry?: string, strikes = 10) => {
    const p = new URLSearchParams({ underlying, strikes: String(strikes) });
    if (expiry) p.set("expiry", expiry);
    return req<OptionChainResponse>(`/api/dhan/option-chain?${p.toString()}`);
  },
  dhanInstruments: (segment: string, q = "", limit = 50) =>
    req<Record<string, unknown>[]>(
      `/api/dhan/instruments?segment=${encodeURIComponent(segment)}&q=${encodeURIComponent(q)}&limit=${limit}`
    ),

  dataStore: () => req<DataStoreRow[]>("/api/data/store"),
  events: () => req<{ rows: Record<string, unknown>[]; raw: string }>("/api/data/events"),
  saveEvents: (raw: string) => req<{ status: string }>("/api/data/events", { method: "PUT", body: JSON.stringify({ raw }) }),
  logs: (worker = "all", limit = 200) =>
    req<TelemetryEvent[]>(`/api/logs?worker=${encodeURIComponent(worker)}&limit=${limit}`),
};
