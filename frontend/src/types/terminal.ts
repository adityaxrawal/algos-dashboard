export type WorkspaceId =
  | "MONITOR"
  | "F1_FLEET"
  | "F2_STRATEGY"
  | "F3_INSTRUMENTS"
  | "F4_BACKTEST"
  | "F5_BLOTTER"
  | "F6_DATA"
  | "F7_LOGS"
  | "F8_SETTINGS"
  | "F9_BROKER"
  | "F10_SYSTEM"
  | "F11_ACCOUNT"
  | "F12_RESEARCH"
  | "F13_LIBRARY";










export interface DhanStatus {
  has_credentials: boolean;
  connected: boolean;
  client_id_masked: string;
  live_trading_enabled: boolean;
  cached_instruments: string[];
  error: string | null;
  error_code?: string | null;
}


/** GET /api/health */
export interface HealthDTO {
  status: string;
  server_time_ist: string;
  utc_time: string;
  db_ok: boolean;
  manager_ok?: boolean;
  live_trading_enabled: boolean;
  dhan_credentials_configured: boolean;
  workers_running: number;
  outbox_pending: number;
}

/** GET /api/ops/preflight */
export interface PreflightReportDTO {
  passed: boolean;
  checks: Record<string, boolean>;
  blockers: string[];
  warnings: string[];
  public_ip: string | null;
  registered_ips: string[];
  token_validity: string | null;
  hours_until_token_expiry: number | null;
  checked_at_ist: string | null;
}

/** GET /api/ops/promotion/{strategy} */




export interface JobRecord {
  job_id: string;
  kind: string;
  status: "queued" | "running" | "completed" | "failed";
  progress: number;
  created_at: string;
  finished_at: string | null;
  logs: string[];
  result: Record<string, unknown> | null;
  error: string | null;
  error_code?: string | null;
}


export interface TelemetryEvent {
  ts: string;
  type: string;
  worker: string;
  level: string;
  data: Record<string, unknown>;
}

export interface BarPoint {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  /** M32: a live (not yet official) bar — charts draw it hollow. */
  provisional?: boolean;
}









export interface AuditLogRowDTO {
  id: number;
  actor: string;
  action: string;
  target: string;
  details: Record<string, unknown>;
  ts_utc: string;
}

export interface ReconcileResultDTO {
  modelled_total_inr: number;
  actual_total_inr: number;
  total_diff_inr: number;
  line_items: { item: string; modelled_inr: number; actual_inr: number; diff_inr: number; diff_pct: number }[];
}

export interface DurableEventDTO {
  event_id: number;
  run_id: string | null;
  event_type: string;
  severity: string;
  payload: Record<string, unknown>;
  ts_utc: string;
}
