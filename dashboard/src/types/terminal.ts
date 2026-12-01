export type WorkspaceId =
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
  | "F11_ACCOUNT";










export interface DhanStatus {
  has_credentials: boolean;
  connected: boolean;
  client_id_masked: string;
  live_trading_enabled: boolean;
  cached_instruments: string[];
  error: string | null;
  error_code?: string | null;
}

export interface DhanAccountSnapshot {
  connected: boolean;
  error: string | null;
  funds: Record<string, unknown>;
  positions: Record<string, unknown>[];
  holdings: Record<string, unknown>[];
  orders: Record<string, unknown>[];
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

export interface DataStoreRow {
  symbol: string;
  timeframe: string;
  is_demo?: boolean;
  bars: number;
  first_ts: string | null;
  last_ts: string | null;
  size_kb: number;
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
}







export interface OutboxAlertDTO {
  alert_id: string;
  dedupe_key: string | null;
  severity: string;
  subject: string;
  body: string;
  status: "PENDING" | "SENT" | "FAILED";
  attempts: number;
  next_retry_at: string | null;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
}

export interface SanitizedSettingsDTO {
  dhan_credentials_configured: boolean;
  dhan_client_id_masked: string;
  live_trading_enabled: boolean;
  paper_capital: number;
  data_dir: string;
  smtp_configured: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_user: string;
  smtp_recipients: string[];
  api_token_required: boolean;
  default_risk_limits: Record<string, unknown>;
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
