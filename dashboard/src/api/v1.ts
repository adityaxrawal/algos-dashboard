/**
 * Typed client for the versioned API surface (`/api/v1`, docs/API_SPEC.md).
 * Hand-written for M1; OpenAPI-generated types land with the M4 client codegen.
 */
import { req } from "./client";

// ---- shared ---------------------------------------------------------------

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
  has_more: boolean;
}

export interface JobV1 {
  job_id: string;
  kind: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  progress: number;
  params: Record<string, unknown> | null;
  result: Record<string, unknown> | null;
  error: string | null;
  error_code: string | null;
  created_at: string;
  updated_at?: string;
  logs: string[];
  cancel_requested: boolean;
}

export const TIMEFRAMES = ["1m", "5m", "15m", "25m", "60m", "daily"] as const;
export type Timeframe = (typeof TIMEFRAMES)[number];

// ---- backtests / strategies ------------------------------------------------

export interface StrategySummary {
  strategy_id: string;
  name: string;
  version: string;
  summary: string;
  has_params_schema: boolean;
}

export interface JsonSchemaProp {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
}

export interface StrategySchemaResp {
  schema: { properties?: Record<string, JsonSchemaProp>; required?: string[] };
  defaults: Record<string, unknown>;
  version: string;
}

export interface BacktestRunRow {
  run_id: string;
  strategy: string;
  timeframe: string;
  date_from: string;
  date_to: string;
  status: string;
  config_hash: string;
  created_at: string;
  metrics?: Record<string, unknown>;
  [k: string]: unknown;
}

export interface BacktestBody {
  strategy_id: string;
  symbols: { symbol: string; segment: string; instrument: string; security_id?: string }[];
  timeframe: string;
  from: string;
  to: string;
  initial_capital: string;
  slippage_bps: number;
  params: Record<string, unknown>;
  allow_overnight: boolean;
  force_intraday_squareoff: boolean;
  oos_split_date?: string | null;
  risk: Record<string, number>;
}

export interface BacktestDetail {
  run_id: string;
  status?: string; // only while queued/running (no manifest yet)
  job_id?: string;
  error?: string | null;
  config: Partial<BacktestBody> & Record<string, unknown>;
  config_hash: string | null;
  code_git_hash: string | null;
  data_version_hash: string | null;
  metrics?: Record<string, unknown>;
  skipped_trades?: Record<string, number>;
  rejected_count?: number;
}

export interface SegmentStats {
  trades: number;
  net_pnl: number;
  win_rate: number | null;
  avg_pnl: number | null;
  profit_factor: number | null;
}

export interface BacktestMetricsResp {
  run_id: string;
  metrics: Record<string, unknown>;
  breakdowns: {
    by_year: Record<string, number>;
    by_month: Record<string, number>;
    by_day_of_week: Record<string, number>;
    in_vs_out_of_sample: {
      split_date: string;
      rule: string;
      in_sample: SegmentStats;
      out_of_sample: SegmentStats;
    } | null;
  };
  skipped_trades: Record<string, number>;
  rejected_count: number | null;
}

// ---- system ---------------------------------------------------------------

export interface SystemStatus {
  generated_at: string;
  version: string;
  db: { ok: boolean; schema_version: number };
  jobs: Record<string, number>;
  dhan: { credentials_configured: boolean };
  data: {
    root: string;
    symbols_with_files: Record<string, number>;
    coverage_cells: number;
  };
  instruments: { rows: number };
}

// ---- instruments ----------------------------------------------------------

export interface InstrumentV1 {
  instrument_id: string;
  symbol: string;
  name: string | null;
  segment: string;
  instrument_type: string;
  security_id: string | null;
  lot_size: number | null;
  tick_size: string | null;
  expiry: string | null;
  strike: string | null;
  option_type: string | null;
  underlying: string | null;
  margin_pct: string | null;
  kind: string;
  master_synced_at: string | null;
}

// ---- market data ----------------------------------------------------------

export interface CoverageCell {
  symbol: string;
  timeframe: string;
  first_ts: string | null;
  last_ts: string | null;
  bar_count: number;
  updated_at?: string;
}

export interface CoverageResp {
  source: "table" | "scan";
  generated_at: string;
  cells: CoverageCell[];
}

export interface IngestBody {
  symbols: { symbol: string; segment: string; instrument: string; security_id?: string }[];
  timeframe: string;
  from: string;
  to: string;
  on_gap?: "fill" | "skip";
}

export interface Candle {
  ts: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: number;
}

export interface Gap {
  symbol: string;
  timeframe: string;
  kind: "missing_day" | "intraday";
  gap_start: string;
  gap_end: string;
  missing_bars: number;
}

export interface QualityFinding {
  symbol: string;
  timeframe: string;
  check: string;
  severity: "error" | "warning" | "info";
  ts: string;
  detail: string;
}

// ---- broker (BRK-*) -------------------------------------------------------

export interface BrokerStatus {
  credentials_configured: boolean;
  client_id_masked: string;
  token: {
    configured: boolean;
    valid: boolean;
    validity?: string;
    expires_at?: string;
    hours_until_expiry?: number;
  };
  data_plan: { configured: boolean; active: boolean; plan?: string; validity?: string };
  api_health: { reachable: boolean; checked_at: string; error?: string; latency_source?: string };
  checked_at: string;
}

export interface IpStatus {
  current_ip: string | null;
  registered_ips: string[];
  whitelisted: boolean | null;
  checked_at: string;
  note: string;
}

// ---- RT-01 frame -----------------------------------------------------------

export interface StreamFrame {
  seq: number;
  channel: string;
  ts: string;
  type: "snapshot" | "delta" | "heartbeat";
  data: Record<string, unknown>;
}

// ---- account (ACC-*) ------------------------------------------------------

export interface Reconciliation {
  status: "match" | "mismatch" | "no_local";
  diffs: { symbol: string; security_id: string; local_qty: number; broker_qty: number; delta: number }[];
  local_count: number;
  broker_count: number;
  checked_at: string;
}

export type AccountListResp = Page<Record<string, unknown>> & {
  synced_at: string | null;
  source: string;
  reconciliation?: Reconciliation;
};

// ---- watchlists ------------------------------------------------------------

export interface WatchlistSummary {
  watchlist_id: string;
  name: string;
  item_count: number;
  created_at: string;
  updated_at: string;
}

export interface WatchlistItem {
  instrument_id: string;
  position: number;
  symbol: string | null;
  segment: string | null;
  instrument_type: string | null;
  security_id: string | null;
  lot_size: number | null;
  expiry: string | null;
  strike: string | null;
  option_type: string | null;
  kind: string | null;
  in_master: boolean;
}

export interface WatchlistDetail extends WatchlistSummary {
  items: WatchlistItem[];
}

// ---- calls ----------------------------------------------------------------

const qs = (params: Record<string, string | number | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
};

export const v1 = {
  // SYS
  health: () => req<{ status: string; utc_time: string; db_ok: boolean; version: string }>("/api/v1/health"),
  status: () => req<SystemStatus>("/api/v1/system/status"),
  jobs: (params: { status?: string; kind?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<JobV1>>(`/api/v1/system/jobs${qs(params)}`),
  job: (id: string) => req<JobV1>(`/api/v1/system/jobs/${encodeURIComponent(id)}`),
  cancelJob: (id: string) => req<JobV1>(`/api/v1/system/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  resumeJob: (id: string) =>
    req<{ job_id: string; status: string; resumed_from: string }>(
      `/api/v1/system/jobs/${encodeURIComponent(id)}/resume`,
      { method: "POST" },
    ),
  retryJob: (id: string) =>
    req<{ job_id: string; status: string; retried_from: string }>(
      `/api/v1/system/jobs/${encodeURIComponent(id)}/retry`,
      { method: "POST" },
    ),

  // INS
  syncInstruments: (body: { segments?: string[]; refresh?: boolean } = {}) =>
    req<{ job_id: string; status: string; submitted_at: string }>("/api/v1/instruments/sync", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  instruments: (params: { q?: string; segment?: string; instrument_type?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<InstrumentV1>>(`/api/v1/instruments${qs(params)}`),

  // BRK
  brokerStatus: (refresh = false) => req<BrokerStatus>(`/api/v1/broker/status${qs({ refresh: refresh ? "true" : "" })}`),
  putCredentials: (body: { client_id: string; access_token: string }) =>
    req<void>("/api/v1/broker/credentials", { method: "PUT", body: JSON.stringify(body) }),
  renewToken: () => req<BrokerStatus>("/api/v1/broker/token/renew", { method: "POST" }),
  ipStatus: () => req<IpStatus>("/api/v1/broker/ip-status"),

  // ACC
  funds: (refresh = false) =>
    req<{ funds: Record<string, unknown>; synced_at: string | null; source: string }>(
      `/api/v1/account/funds${qs({ refresh: refresh ? "true" : "" })}`,
    ),
  accountList: (
    block: "holdings" | "positions" | "orders" | "trades",
    params: { refresh?: boolean; status?: string; limit?: number; cursor?: string } = {},
  ) => req<AccountListResp>(`/api/v1/account/${block}${qs({ ...params, refresh: params.refresh ? "true" : "" })}`),
  syncAccount: () =>
    req<{ job_id: string; status: string; submitted_at: string }>("/api/v1/account/sync", { method: "POST" }),

  // INS-04..08 watchlists
  watchlists: () => req<{ items: WatchlistSummary[] }>("/api/v1/watchlists"),
  createWatchlist: (name: string) =>
    req<WatchlistSummary>("/api/v1/watchlists", { method: "POST", body: JSON.stringify({ name }) }),
  getWatchlist: (id: string) => req<WatchlistDetail>(`/api/v1/watchlists/${encodeURIComponent(id)}`),
  updateWatchlist: (id: string, patch: { name?: string; instrument_ids?: string[] }) =>
    req<WatchlistDetail>(`/api/v1/watchlists/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  deleteWatchlist: (id: string) =>
    req<void>(`/api/v1/watchlists/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // STR / BT
  strategies: () => req<Page<StrategySummary>>("/api/v1/strategies"),
  strategySchema: (id: string) => req<StrategySchemaResp>(`/api/v1/strategies/${encodeURIComponent(id)}/schema`),
  runBacktest: (body: BacktestBody) =>
    req<{ run_id: string; job_id: string; queue_position: number }>("/api/v1/backtests", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  backtests: (params: { strategy?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<BacktestRunRow>>(`/api/v1/backtests${qs(params)}`),
  backtest: (id: string) => req<BacktestDetail>(`/api/v1/backtests/${encodeURIComponent(id)}`),
  backtestMetrics: (id: string) => req<BacktestMetricsResp>(`/api/v1/backtests/${encodeURIComponent(id)}/metrics`),
  backtestEquity: (id: string) =>
    req<Page<{ ts: string; equity: number }>>(`/api/v1/backtests/${encodeURIComponent(id)}/equity?limit=5000`),
  backtestTrades: (id: string) =>
    req<Page<Record<string, unknown>>>(`/api/v1/backtests/${encodeURIComponent(id)}/trades?limit=500`),
  compareBacktests: (ids: string[]) =>
    req<{ items: { run_id: string; config: BacktestDetail["config"]; metrics: Record<string, unknown> }[] }>(
      `/api/v1/backtests/compare?ids=${ids.map(encodeURIComponent).join(",")}`,
    ),
  deleteBacktest: (id: string) => req<void>(`/api/v1/backtests/${encodeURIComponent(id)}`, { method: "DELETE" }),
  backtestExportUrl: (id: string, what: "trades" | "equity" | "metrics") =>
    `/api/v1/backtests/${encodeURIComponent(id)}/export?what=${what}`,

  // MD
  coverage: (params: { source?: "table" | "scan"; timeframe?: string; symbol?: string } = {}) =>
    req<CoverageResp>(`/api/v1/market-data/coverage${qs(params)}`),
  ingest: (body: IngestBody) =>
    req<{ job_id: string; status: string; fingerprint: string; submitted_at: string }>("/api/v1/market-data/ingest", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  candles: (params: { symbol: string; timeframe: string; limit?: number; from?: string; to?: string }) =>
    req<Page<Candle> & { symbol: string; timeframe: string; generated_at: string }>(
      `/api/v1/market-data/candles${qs(params)}`,
    ),
  gaps: (params: { timeframe: string; symbol?: string }) =>
    req<{ timeframe: string; generated_at: string; items: Gap[] }>(`/api/v1/market-data/gaps${qs(params)}`),
  quality: (params: { symbol: string; timeframe: string; check?: string; limit?: number }) =>
    req<{ symbol: string; timeframe: string; checks_run: string[]; generated_at: string; items: QualityFinding[] }>(
      `/api/v1/market-data/quality${qs(params)}`,
    ),
};
