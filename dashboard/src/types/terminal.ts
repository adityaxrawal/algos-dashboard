export type WorkspaceId =
  | "F1_FLEET"
  | "F2_STRATEGY"
  | "F3_ORB"
  | "F4_BACKTEST"
  | "F5_BLOTTER"
  | "F6_DATA"
  | "F7_LOGS"
  | "F8_SETTINGS";

export type StrategyMode = "paper" | "live";
export type StrategyTabMode = "backtest" | "paper" | "live";

export interface SymbolSpec {
  symbol: string;
  segment: string;
  instrument: string;
  security_id?: string;
  lot_size?: number;
  margin_pct?: number;
}

export interface StrategyConfig {
  config_file?: string;
  strategy: string;
  mode: string;
  timeframe: string;
  capital: number;
  bar_interval_min: number;
  poll_seconds?: number;
  entry_start: string;
  entry_end: string;
  square_off: string;
  allow_overnight: boolean;
  slippage_bps?: number;
  max_loss_per_day_inr: number | null;
  max_positions: number | null;
  symbols: SymbolSpec[];
  params: Record<string, unknown>;
}

export interface HeartbeatPosition {
  quantity: number;
  avg_price: number;
  ltp: number;
  unrealized_pnl: number;
  product: string;
  tag: string;
}

export interface Heartbeat {
  strategy: string;
  mode: StrategyMode;
  status: string;
  paused?: boolean;
  pid: number;
  ts: string;
  cash: number;
  equity: number;
  daily_pnl: number;
  kill_switch: boolean;
  pending_orders: number;
  consecutive_errors?: number;
  last_error?: string | null;
  positions: Record<string, HeartbeatPosition>;
  strategy_state?: Record<string, unknown>;
}

export interface Deployment {
  strategy: string;
  mode: StrategyMode;
  timeframe: string;
  status: "running" | "paused" | "stopped" | "halted" | string;
  is_running: boolean;
  is_paused: boolean;
  config: StrategyConfig;
  heartbeat: Heartbeat | null;
  strategy_state: Record<string, unknown>;
}

export interface JournalKPIs {
  n_trades: number;
  wins: number;
  win_rate_pct: number;
  net_pnl: number;
  gross_pnl: number;
  total_costs: number;
}

export interface JournalState {
  trades: Record<string, unknown>[];
  fills: Record<string, unknown>[];
  orders: Record<string, unknown>[];
  daily_pnl: { exit_ts: string; net_pnl: number }[];
  counts: { trades: number; fills: number; orders: number };
  kpis: JournalKPIs;
}

export interface PositionsResponse {
  heartbeats: Heartbeat[];
  positions: {
    strategy: string;
    mode: string;
    symbol: string;
    quantity: number;
    avg_price: number;
    ltp: number;
    unrealized_pnl: number;
    product: string;
    tag: string;
    stop: number | null;
  }[];
}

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
export interface PromotionResultDTO {
  strategy: string;
  passed: boolean;
  sessions: number;
  n_trades: number;
  paper_expectancy_inr: number | null;
  backtest_expectancy_inr: number | null;
  divergence_pct: number | null;
  checks: Record<string, boolean>;
  reasons: string[];
  thresholds: Record<string, number>;
}

export interface BacktestContext {
  strategy: string;
  timeframe: string;
  symbols: string[];
  available_symbols: string[];
  missing_symbols: string[];
  has_data: boolean;
  demo_available?: boolean;
  min_date: string | null;
  max_date: string | null;
  total_bars: number;
  has_dhan_credentials: boolean;
  max_intraday_years?: number;
  supports_10y?: boolean;
}

export interface BacktestSummary {
  total_return_pct?: number;
  cagr_pct?: number;
  sharpe?: number;
  sortino?: number;
  calmar_ratio?: number;
  max_drawdown_pct?: number;
  max_drawdown_inr?: number;
  win_rate_pct?: number;
  profit_factor?: number | null;
  expectancy_inr?: number;
  n_trades?: number;
  avg_holding_days?: number;
  exposure_pct?: number;
  annualized_vol_pct?: number;
  avg_win_inr?: number;
  avg_loss_inr?: number;
  payoff_ratio?: number;
  recovery_factor?: number;
  max_consec_wins?: number;
  max_consec_losses?: number;
  total_costs_inr?: number;
  alpha_annual_pct?: number | null;
  beta?: number | null;
  max_drawdown_duration_days?: number;
  turnover_inr?: number;
  cost_drag_pct?: number;
  max_single_trade_profit_pct?: number;
  max_single_day_profit_pct?: number;
  best_trade_inr?: number;
  worst_trade_inr?: number;
  [key: string]: unknown;
}

export interface BacktestDiagnostics {
  available: boolean;
  run_id: string;
  skipped_trades: Record<string, number>;
  rejected_count: number;
  rejection_reasons: Record<string, number>;
  orders_total: number;
  orders_filled: number;
  orders_rejected: number;
  orders_expired: number;
  fills_total: number;
  final_cash?: number;
  symbols?: string[];
  params?: Record<string, unknown>;
  risk_limits?: Record<string, unknown>;
}

/** ORB analytics report — served verbatim by GET /api/orb/runs/{name}/report.
 *  All figures are backend-computed (orb/analytics.py); the frontend only formats. */
export interface OrbPeriodRow {
  bucket: string;
  n_trades: number;
  net_pnl: number;
  win_rate_pct: number;
}

export interface OrbMonthlyReturn {
  month: string;
  ending_equity: number;
  return_pct: number;
}

export interface OrbRiskTrade {
  tag?: string;
  side?: string;
  quantity?: number;
  meta_init_risk?: number;
  meta_risk_inr?: number;
  meta_per_unit_risk?: number;
  meta_or_width?: number;
  net_pnl?: number;
  realized_r?: number;
  [key: string]: unknown;
}

export interface OrbReport {
  name?: string;
  starting_capital: number;
  final_equity: number;
  absolute_pnl_inr: number;
  total_return_pct: number;
  noncompounded_return_pct: number;
  cagr_pct: number | null;
  cagr_status: "ok" | "not_meaningful" | "blowup";
  sharpe?: number;
  sortino?: number;
  annualized_vol_pct?: number;
  max_drawdown_pct: number;
  max_drawdown_inr: number;
  n_trades: number;
  win_rate_pct: number;
  profit_factor: number | null;
  expectancy_inr: number;
  avg_win_inr: number;
  avg_loss_inr: number;
  payoff_ratio: number | null;
  gross_profit_inr: number;
  gross_loss_inr: number;
  best_trade_inr: number;
  worst_trade_inr: number;
  max_consec_wins: number;
  max_consec_losses: number;
  total_costs_inr: number;
  turnover_inr: number;
  cost_drag_pct: number;
  by_day: OrbPeriodRow[];
  by_month: OrbPeriodRow[];
  by_year: OrbPeriodRow[];
  monthly_returns: OrbMonthlyReturn[];
  risk_sizing: {
    per_trade: OrbRiskTrade[];
    avg_realized_r: number;
    total_realized_r: number;
  };
  skipped_trades: Record<string, number>;
  is_modelled: boolean;
  vehicle?: string;
  symbols?: string[];
  charge_totals_inr?: Record<string, number>;
  data_reports?: Record<string, unknown>[];
  [key: string]: unknown;
}

export interface ValidationReport {
  name: string;
  verdict: string;
  n_trades?: number;
  selection_score?: number;
  overall?: BacktestSummary;
  walk_forward?: Record<string, unknown>;
  regimes?: Record<string, unknown>[];
  cost_stress?: Record<string, unknown>[];
  param_sensitivity?: Record<string, unknown>[];
  [key: string]: unknown;
}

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

export interface StrategyBarsResponse {
  strategy: string;
  symbol: string;
  timeframe: string;
  symbols?: string[];
  last_ts?: string | null;
  bars: BarPoint[];
  overlays: Record<string, { time: string; value: number }[]>;
}

export interface StrategyParamSpecDTO {
  name: string;
  type_name: string;
  default: unknown;
  min_val: number | null;
  max_val: number | null;
  description: string;
}

export interface StrategySpecDTO {
  strategy_id: string;
  name: string;
  hypothesis: string;
  timeframe: string;
  supported_instruments: string[];
  warmup_bars: number;
  allows_overnight: boolean;
  min_symbols?: number;
  max_symbols?: number | null;
  params: StrategyParamSpecDTO[];
}

export interface InstrumentSearchItemDTO {
  symbol: string;
  segment: string;
  instrument: string;
  security_id: string;
  lot_size: number;
  margin_pct: number;
  tick_size: number;
  expiry: string | null;
  strike: number | null;
  option_type: string;
  underlying: string;
  kind: "logical" | "contract";
  bars?: { daily: boolean; "5m": boolean; "1m": boolean };
}

export interface InstrumentSearchResponseDTO {
  items: InstrumentSearchItemDTO[];
  cached_segments: string[];
  supported_instruments: string[];
}

export interface CapabilityCheckDTO {
  strategy_id: string;
  timeframe: string;
  eligible: boolean;
  reasons: string[];
  per_symbol: Record<string, { instrument_type: string; supported: boolean; bars: number | null; eligible: boolean; reasons: string[] }>;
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
