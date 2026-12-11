import type { FillPayload } from "../views/fillModel";
import type { RangeSpec, Significance } from "../views/research/researchTypes";
import type { FnoPayload } from "../views/fnoTypes";
import type { UniversePayload } from "../views/universeTypes";
import type { SizingPayload } from "../views/sizingTypes";
import type { CalendarDay } from "../utils/sessionTypes";
import type { EventRow } from "../utils/eventTypes";
/**
 * Typed client for the versioned API surface (`/api/v1`, docs/api/reference.md).
 * Hand-written for M1; OpenAPI-generated types land with the M4 client codegen.
 */
import { req } from "./client";
import type { components } from "./schema.gen";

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

// ---- backtests / strategies ------------------------------------------------

interface StrategySummary {
  strategy_id: string;
  name: string;
  version: string;
  summary: string;
  has_params_schema: boolean;
  /** M31.3: bar timeframes the plugin supports ([] = any). */
  timeframes?: string[];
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

interface StrategySchemaResp {
  schema: { properties?: Record<string, JsonSchemaProp>; required?: string[] };
  defaults: Record<string, unknown>;
  version: string;
}

/** M23.1: cumulative return since start vs the gate OOS band's 5th–95th percentile at the same session count. */
export interface EdgeState {
  status: "no_band" | "warming" | "inside" | "above" | "below";
  sessions: number;
  cum_return?: number;
  p5?: number;
  p95?: number;
  why?: string;
  breaches?: number;
  halved_on?: string;
  stopped_on?: string;
  judged_session?: string | null;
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
  symbols: { symbol: string; segment?: string; instrument?: string; security_id?: string }[];
  timeframe: string;
  from: string;
  to: string;
  initial_capital: string;
  slippage_bps: number;
  params: Record<string, unknown>;
  allow_overnight: boolean;
  force_intraday_squareoff: boolean;
  oos_split_date?: string | null;
  benchmark?: string | null;
  risk: Record<string, number>;
  sizing?: SizingPayload;
  adjust_volume?: boolean;
  universe?: UniversePayload;
  fno?: FnoPayload;
  fill_model?: FillPayload;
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
  warnings?: string[];
  metrics?: Record<string, unknown>;
  skipped_trades?: Record<string, number>;
  rejected_count?: number;
}

export interface SegmentStats {
  trades: number;
  net_pnl: string;
  win_rate: number | null;
  avg_pnl: string | null;
  profit_factor: number | null;
}

interface BacktestMetricsResp {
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

// ---- deployments / risk (paper) --------------------------------------------

export type DeploymentState =
  | "created" | "preflight" | "running" | "pausing" | "paused" | "stopping" | "stopped" | "errored" | "failed";

export interface DeploymentV1 {
  deployment_id: string;
  strategy_id: string;
  mode: "paper" | "live";
  state: DeploymentState;
  params: Record<string, unknown>;
  instrument_ids: string[];
  session: Record<string, unknown>;
  risk: Record<string, number>;
  capital: string;
  /** M21: which sleeve breaker (besides `account`) governs this deployment. */
  sleeve?: "equity" | "fno";
  source_run_id?: string | null;
  config_hash?: string | null;
  tested?: boolean;
  /** M31.3: the bar timeframe the loop runs ("daily", "5m", …). */
  timeframe?: string;
  /** M31.3: set when created from a gated config (F13 → CREATE PAPER). */
  gate?: { prereg: string; underlying: string } | null;
  /** M23: factor (0, 1] new entries are scaled by (edge-decay halving, or the owner with a reason). */
  size_factor?: number;
  /** M23.1: the edge-decay monitor's last judgement (null until the first completed session is checked). */
  edge?: EdgeState | null;
  created_at: string;
  started_at: string | null;
  stopped_at: string | null;
  last_heartbeat_at: string | null;
  error: string | null;
}

interface DeploymentCreateBody {
  strategy_id: string;
  mode: "paper" | "live";
  params: Record<string, unknown>;
  instrument_ids?: string[];
  universe?: string;
  capital: string;
  risk: Record<string, number>;
  sizing?: SizingPayload;
  fno?: FnoPayload;
  allow_overnight?: boolean;
  session?: Record<string, string>;
  source_run_id?: string;
  timeframe?: string;
}

export interface ResearchBody {
  kind: "optimize" | "walk_forward";
  base: BacktestBody;
  param_ranges: Record<string, RangeSpec>;
  method: "grid" | "random";
  max_iterations: number;
  objective: string;
  seed: number;
  holdout_pct?: number;
  n_windows?: number;
  train_ratio?: number;
  wf_mode?: "rolling" | "anchored";
  purge_bars?: number;
}

export interface ResearchTrial {
  params: Record<string, unknown>;
  objective: number | null;
  n_trades: number;
  metrics: Record<string, number | null>;
  error: string | null;
}

export interface ResearchFold {
  index: number;
  train_start: string;
  train_end: string;
  test_start: string;
  test_end: string;
  best_params: Record<string, unknown> | null;
  is_objective: number | null;
  oos_objective: number | null;
  oos_metrics: Record<string, number | null>;
  oos_trades: number;
}

export interface ResearchResult {
  run_id: string;
  kind: "optimize" | "walk_forward";
  objective: string;
  created_at: string;
  config_hash: string;
  code_git_hash: string;
  data_version_hash: string;
  request: Record<string, unknown>;
  // optimize
  info?: { method: string; grid_size: number; n: number; sampled: boolean; seed: number };
  trials?: ResearchTrial[];
  best?: ResearchTrial | null;
  overfitting?: (Significance & { psr_vs_zero: number; expected_max_sharpe: number; n_trials: number; sharpe_std: number }) | null;
  sensitivity?: Record<string, { value: unknown; mean_objective: number; n: number }[]>;
  holdout?: { start: string; end: string; params: Record<string, unknown>; objective: number | null; n_trades: number; in_sample_objective: number | null } | null;
  period?: { start: string; train_start: string; train_end: string; end: string };
  // walk-forward
  folds?: ResearchFold[];
  summary?: {
    n_folds: number; mean_is_objective: number | null; mean_oos_objective: number | null; degradation_ratio: number | null;
    oos_total_return_pct: number | null; oos_sharpe: number | null; profitable_folds: number;
  };
  param_stability?: Record<string, { values: unknown[]; distinct: number; mode: unknown; mode_share: number | null }>;
  oos_equity?: [string, number][];
}

export interface ResearchRow {
  run_id: string;
  kind: string;
  objective: string;
  strategy_id: string | null;
  symbols: string[];
  created_at: string;
  best_objective: number | null;
  oos_sharpe: number | null;
}

export interface MonteCarloResult {
  run_id: string;
  source: string;
  method: string;
  n_sims: number;
  n_obs: number;
  final_return: Record<string, number>;
  max_drawdown: Record<string, number>;
  prob_loss: number;
  dd_threshold: number;
  prob_drawdown_exceeds: number;
}

interface BacktestAnalytics {
  run_id: string;
  window: number;
  es_95_pct?: number | null;
  rolling: { ts: string; sharpe: number; vol_pct: number }[];
  benchmark: {
    n_days: number; beta: number | null; alpha_annual_pct: number | null; correlation: number | null;
    tracking_error_pct: number; information_ratio: number | null; up_capture: number | null; down_capture: number | null;
  } | null;
  regime_source: string | null;
  regimes: { dimension: string; regime: string; days: number; mean_daily_pct: number; ann_sharpe: number | null; total_return_pct: number; win_day_pct: number }[];
  excursions: {
    summary: { n_trades: number; median_mae_pct: number | null; median_mfe_pct: number | null; median_capture_pct: number | null; winners_mae_p90_pct: number | null };
    trades: { symbol: string; side: string; entry_ts: string; exit_ts: string; net_pnl: number; mae_pct: number | null; mfe_pct: number | null; capture_pct: number | null }[];
  };
  costs: {
    gross_pnl: string; net_pnl: string; charges_total: string; charges_by_type: Record<string, string>;
    slippage_cost: string | null; ideal_pnl: string | null; friction_pct_of_ideal: number | null; n_fills: number;
  };
}

export interface DriftSide {
  n_trades: number; win_rate_pct: number | null; avg_net_pnl: string | null; avg_gross_pnl: string | null; avg_cost: string | null;
  trading_days: number; trades_per_day: number | null; avg_slippage_bps: number | null; es_95_pct?: number | null; n_fills: number;
}

interface DriftReport {
  run_id: string;
  deployment: { deployment_id: string; strategy_id: string; mode: string; state: string };
  comparable: boolean;
  reason: string | null;
  window: { from: string; to: string } | null;
  live: DriftSide | null;
  backtest: DriftSide | null;
  strategy_matches: boolean;
  flags: { id: string; level: "info" | "warn" | "bad"; text: string }[];
}

interface CorporateAction { id: string; symbol: string; ex_date: string; kind: "split" | "bonus"; factor: number; note: string; source: string }
interface VolumeAnomaly { date: string; ratio: number; direction: "up" | "down"; suggested_factor: number | null; already_recorded: boolean }
export interface UniverseSummary {
  name: string; n_rows: number; n_symbols: number; from: string; to: string;
  /** Generated by `algod constituents-build` (or locked with `algod universe-lock`): the UI cannot replace or delete it. */
  read_only: boolean; generated_by: string | null; content_hash: string | null; built_at: string | null;
}
export type HealthStatus = "green" | "amber" | "red" | "missing" | "info";
export interface DatasetHealth {
  id: string; label: string; group: string; monitored: boolean;
  last_date: string | null; expected_date: string | null; lag_days: number | null;
  errors: number; error_sample: string; rows: number | null; status: HealthStatus;
  /** Dhan bar stores only: symbols stored, how many are behind the expected date, newest/first bar date. */
  symbols?: number; behind?: number; newest_date?: string | null; first_date?: string | null;
  /** Margin sheet only: changes in the newest snapshot vs the one before (null = first snapshot / no report). */
  last_diff?: { leverage: number; surveillance: number } | null;
  /** Holiday calendar only: days until the official NSE list ends (negative once past). */
  days_left?: number;
  /** M25.9 fno_margin_sample row: false = the sample was taken outside market hours. */
  in_session?: boolean | null;
}
export interface NightlyStep { name: string; rc: number; seconds: number }
export interface NightlyCard {
  installed: boolean; state: "never" | "running" | "ok" | "failed" | "unreadable"; started_at: string | null; ended_at: string | null;
  exit_code: number | null; steps: NightlyStep[]; log: string | null; log_tail: string[]; next_run: string;
}
interface Nifty500HistoryResp {
  as_of: string;
  members: string[];
  changes: Record<string, string>[];
  corrections: Record<string, string>[];
  conflicts: { symbol: string; note: string }[];
}

export interface DataHealth {
  as_of: string; datasets: DatasetHealth[]; nightly: NightlyCard;
  token: { configured?: boolean; valid?: boolean | null; expires_at?: string | null; hours_left?: number | null };
  report: { name: string; modified: string } | null;
  summary: { status: "green" | "amber" | "red"; red: string[]; amber: string[] };
}
export type CoverageStatus = "ok" | "no_session" | "not_published" | "error" | "missing" | "closed";
interface DatasetDetail {
  dataset: string; start: string; end: string; coverage: { date: string; status: CoverageStatus; rows: number | null }[];
  counts: Record<string, number>; errors: { trade_date: string; error: string }[]; duplicates: number; violations: string[];
  rows: number; last_fetch: string | null;
}
export interface ResearchPipelineStep { key: string; label: string; state: "done" | "fail" | "pending" | "skipped"; detail: string }
export interface PipelineCheck { n: string; check: string; value: string; threshold: string; note: string; result: "pass" | "fail" | "untestable" }
export interface PreregCard {
  id: string; title: string; kind: "signal" | "strategy"; approved: string | null;
  outcome: "draft" | "open" | "passed" | "accepted" | "failed" | "spent";
  steps: ResearchPipelineStep[]; gate: GateStatus | null; trials: number;
  signal: { decision: "pass" | "fail" | null; result: string; accepted: boolean; horizon: number | null; signal_id: string | null };
  strategy_ids: string[]; reports: string[]; verdict: string | null; checks: PipelineCheck[];
  overview: { horizon?: string; what?: string; status?: string };
}
interface RegisterRow { id: string; version: number; horizon: number; kind: string; accepted: string; evidence: string; rationale: string }
interface PipelineData {
  preregs: PreregCard[]; register: RegisterRow[];
  holdout: { default_start: string | null; strategies: { strategy_id: string; prereg: string; holdout_start: string; status: GateStatus; ui_reads: number }[] };
}
interface LedgerView {
  rows: { date: string; prereg: string; run: string; config_hash: string; what_changed: string; window: string; result: string; decision: string }[];
  total: number; by_decision: Record<string, number>; trials?: number; trials_by_prereg?: Record<string, number>;
}
interface DocHtml { name?: string; id?: string; title: string; html: string }
export type CheckStatus = "pass" | "warn" | "fail" | "partial" | "none" | "unreadable";
interface FnoCheck {
  id: string; label: string; status: CheckStatus; date: string | null; file: string | null;
  problems: { scope: string; what: string; count: number; sample: string[] }[]; facts: string[]; note: string;
}
export interface SpreadBucket { n: number; median_ticks: number; p75_ticks: number; max_ticks: number }
interface FnoChecks {
  checks: FnoCheck[];
  option_spreads: { found: false; note: string } | { found: true; date: string; age_days: number; file: string; quotes: number; underlyings: Record<string, Record<string, SpreadBucket>> };
}
export type GateStatus = "open" | "passed" | "failed" | "spent";
export interface PreregBinding { strategy_id: string; prereg: string | null; holdout_start: string | null; status: GateStatus | null; trials_recorded: number }
export interface TrialPreview {
  prereg: string | null; status: GateStatus | null; holdout_start: string | null; reads_holdout: boolean;
  locked: boolean; reason: string | null; trials_recorded: number; new_trials: number;
}
interface ScanRow { symbol: string; eligible: boolean; reason: string; adv_inr: number | null; last_close: number | null }

interface LotSizeRow { symbol: string; effective_from: string; lot_size: number; verified: boolean; source: string; note: string }
interface ExpiryRuleRow { underlying: string; kind: "weekly" | "monthly"; effective_from: string; weekday: number; verified: boolean; source: string }

interface ScaffoldPreview { name: string; kind: string; command: string; files: { path: string; content: string }[] }

interface ReportDeployment { deployment_id: string; strategy_id: string; mode: string; state: string; n_trades: number; gross_pnl: string; costs: string; net_pnl: string; win_rate_pct: number | null; avg_slippage_bps: number | null }
interface ReportData {
  period: string; window: { from: string; to: string }; deployments: ReportDeployment[];
  totals: { n_trades: number; gross_pnl: string; costs: string; net_pnl: string };
  kill_switch_events: { layer: number; action: string; reason: string; ts_utc: string }[]; error_logs: number;
  /** M23.2: per sleeve and mode; live rows carry the M21 breaker's drawdown against its stop. */
  sleeves?: ReportSleeve[];
  account?: ReportDD | null;
  /** M23.2: each tested deployment's position in its edge-decay band (M23.1). */
  bands?: ReportBand[];
}
interface ReportDD { drawdown_pct: number; stop_pct: number; dd_used_pct: number | null; tripped: boolean }
export interface ReportSleeve extends Partial<ReportDD> {
  sleeve: string; label: string; mode: string; deployments: number; n_trades: number; gross_pnl: string; costs: string; net_pnl: string;
}
export interface ReportBand {
  deployment_id: string; strategy_id: string; mode: string; state: string; status: string | null; sessions: number | null;
  cum_return: number | null; p5: number | null; p95: number | null; size_factor: number; halved_on: string | null; stopped_on: string | null;
}

export interface FnoSyncResult {
  as_of: string;
  lot_sizes: { confirmed: string[]; changed: { symbol: string; was: number; now: number }[]; added: string[]; unchanged: string[]; conflicts: string[] };
  expiry_rules: {
    confirmed: { underlying: string; kind: string; weekday: number }[]; changed: { underlying: string; kind: string; was: number; now: number }[];
    unchanged: { underlying: string; kind: string; weekday: number }[]; insufficient: { underlying: string; kind: string; distinct_dates: number }[];
  };
}

interface PreflightCheck { id: string; passed: boolean; blocking: boolean; detail: string }
interface PreflightResp { deployment_id: string; ready: boolean; checks: PreflightCheck[] }

export interface OrderFill {
  price: string;
  qty: number;
  ts: string;
  costs: Record<string, string>;
  ref_price?: string | null;
  slippage?: string | null;
  slippage_bps?: string | null;
}
export interface DeploymentOrder {
  order_id: string;
  broker_order_id: string | null;
  symbol: string;
  side: string;
  order_type: string;
  qty: number;
  filled_qty: number;
  state: string;
  reject_reason: string | null;
  leg_group_id?: string | null;
  created_at: string;
  updated_at: string;
  fills: OrderFill[];
}

export interface DeploymentPosition {
  symbol: string;
  security_id: string;
  product: string;
  qty: number;
  avg_price: string;
  opened_at: string | null;
  updated_at: string;
  ltp?: string | null;
  ltp_ts?: string | null;
  unrealized?: string | null;
  notional?: string | null;
  leg_group_id?: string | null;
}

export interface StructureLeg {
  symbol: string;
  side: "BUY" | "SELL";
  qty: number;
  avg_price: string;
  ltp: string | null;
  ltp_ts: string | null;
  unrealized: string | null;
  strike: number | null;
  option_type: "CE" | "PE" | null;
  expiry: string | null;
  underlying: string | null;
  /** Annualised vol used for this leg's Greeks, in %; `iv_source` says whether it was solved from the LTP. */
  iv_pct?: number | null;
  iv_source?: "implied" | "assumed" | null;
}

export interface DeploymentStructure {
  group_id: string;
  underlying: string | null;
  expiry: string | null;
  dte: number | null;
  spot: string | null;
  net_credit: string;
  entry_value: string;
  current_value: string | null;
  unrealized: string | null;
  max_profit: string | null;
  max_loss: string | null;
  breakevens: number[];
  greeks: { delta: number; gamma: number; theta: number; vega: number };
  /** implied = every option leg's vol solved from its LTP; assumed = none could be (15%); mixed = some. */
  greeks_basis?: "implied" | "assumed" | "mixed" | null;
  /** The deployment's `risk.max_loss_per_structure_inr`, null when not set. */
  max_loss_cap?: string | null;
  /** null when no cap is set; true when max loss is above it (or unbounded). */
  over_cap?: boolean | null;
  legs: StructureLeg[];
}

export interface PnlPoint { ts: string; realized: string; unrealized: string; equity: string }
export interface PnlResp {
  deployment_id: string;
  /** Lifetime (since the deployment started). */
  realized: string;
  unrealized: string;
  /** Realized on today's IST trading day only — the figure the engine's daily-loss limit works on. */
  today_realized: string;
  trading_day: string;
  equity: string | null;
  series: PnlPoint[];
}

interface DailyRiskResp {
  trading_day: string;
  /** Worst single deployment's loss today (positive number, "0.00" when none) — what the engine limits per deployment. */
  worst_loss: string;
  worst_deployment_id: string | null;
  worst_positions?: number;
  worst_orders_today?: number;
  deployments: { deployment_id: string; mode: "paper" | "live"; state: string; today_realized: string; today_unrealized: string; today_total: string }[];
}

interface LogRow { id: number; ts: string; level: string; message: string }

export interface KillSwitchState { engaged: boolean; since: string | null; reason: string | null; actor: string | null }
export interface DrawdownBreaker {
  scope: "account" | "equity" | "fno";
  label: string;
  limit_pct: number;
  peak_equity: string;
  peak_date: string | null;
  current_equity: string;
  drawdown_pct: number;
  inr_to_stop: string;
  tripped: boolean;
  tripped_at: string | null;
  release_phrase: string;
}

export interface RiskLimitsResp {
  limits: {
    max_daily_loss: string | null; max_open_positions: string | null; max_orders_per_day: string | null; max_position_value: string | null;
    max_total_capital: string | null; max_symbol_concentration_pct: string | null;
  };
  updated_at: string | null;
  usage: { active_deployments: number; committed_capital: string };
  kill_switch: KillSwitchState;
}
interface IndexQuote {
  symbol: string;
  name: string;
  security_id: string;
  ltp: string | null;
  prev_close: string | null;
  change: string | null;
  change_pct: string | null;
}
interface IndicesResp { items: IndexQuote[]; as_of: string; source: string }

export interface RiskEvent {
  event_id: string;
  type: "kill_switch" | "risk_reject" | "limit_breach";
  ts: string;
  action: string;
  reason: string;
  actor: string;
  deployment_id: string | null;
  symbol?: string;
}

// ---- settings / alerts / orders / presets / promotion / reconciliation -------

interface SettingsResp {
  settings: Record<string, unknown>;
  defaults: {
    timezone_display: string;
    default_capital: string;
    default_slippage_bps: number;
    session: { entry_start: string; entry_end: string; square_off: string };
    fno: { short_option_margin_pct: number; futures_margin_pct: number; expiry_exit_days: number; index_expiry_exit_days: number; option_spread_ticks: number;
      /** OPS-2: measured spread per underlying (ticks); the global value is the fallback. */
      option_spread_ticks_by_underlying?: Record<string, number> };
    margins: { sheet_id: string; equity_intraday_leverage_cap: number };
    capital: { live: string; equity: string; fno: string; account_stop_pct: number; equity_stop_pct: number; fno_stop_pct: number };
    updated_at: string | null;
  };
  calendar: { timezone: string; upcoming_holidays: { date: string; name: string }[] };
  /** M26.5: latest `algod margin-sample` snapshot; overrides the F&O margin defaults per underlying. */
  fno_margin_sample: FnoMarginSample | null;
}
type ProductRates = { MARGIN: number; INTRADAY: number };
export interface FnoMarginSample {
  date: string; sampled_at: string | null; in_session: boolean | null;
  underlyings: Record<string, { rates: { futures: ProductRates; short_option: ProductRates }; mis_equals_nrml: { futures: boolean; short_option: boolean };
    spot: number; lot_size: number; expiry: string }>;
}

export interface CostModelResp {
  defaults: Record<string, number>;
  overrides: Record<string, number>;
  effective: Record<string, number>;
  segments: Record<string, string[]>;
  updated_at: string | null;
}

interface AlertConfig {
  events: Record<string, boolean>;
  recipients: string[];
  daily_summary_time: string;
  effective_recipients: string[];
  smtp: { configured: boolean; host: string; port: number };
  last_sent_at: string | null;
  updated_at: string | null;
}

interface AlertRow {
  alert_id: string;
  severity: string;
  subject: string;
  body: string;
  status: string;
  attempts: number;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
}

export interface OrderRow {
  order_id: string;
  deployment_id: string;
  mode: "paper" | "live" | null;
  strategy_id: string | null;
  broker_order_id: string | null;
  symbol: string;
  side: string;
  order_type: string;
  product: string;
  qty: number;
  filled_qty: number;
  state: string;
  reject_reason: string | null;
  created_at: string;
  updated_at: string;
}
interface OrderDetail extends OrderRow {
  transitions: { from_state: string | null; to_state: string; reason: string | null; ts_utc: string }[];
  fills: (OrderFill & { fill_id: string })[];
}

export interface PresetRow { preset_id: string; strategy_id: string; name: string; params: Record<string, unknown>; updated_at: string }
export interface DriftFlag {
  id: string;
  level: "info" | "warn" | "bad";
  text: string;
}

/** M31.4: the newest gated paper deployment of one line, as the promotion review judges it. */
export interface PaperCheckRow {
  deployment_id: string;
  gate: { prereg: string; underlying: string } | null;
  state: string;
  trades: number;
  measured_fills: number;
  window: string | null;
  baseline: { run_id: string; job_id: string; window: string; state: string; error: string | null } | null;
  paper_slippage_bps: number | null;
  model_slippage_bps: number | null;
  slippage_ratio: number | null;
  flags: DriftFlag[];
  blocked: string[];
}

export interface PaperChecks {
  applies: boolean;
  deployments: PaperCheckRow[];
  blocked: string[];
  bad_flags: (DriftFlag & { deployment_id: string })[];
  needs_explanation: boolean;
  slippage_limit?: number;
  min_trades?: number;
  explanation_min?: number;
}

export interface PromotionStatus {
  strategy_id: string;
  sessions: number;
  required_sessions: number;
  min_session_minutes: number;
  review: {
    decision: string; reviewer: string; notes: string; created_at: string; sessions_counted: number;
    drift_explanation?: string | null;
  } | null;
  passed: boolean;
  paper_checks?: PaperChecks;
}

interface ReconciliationState {
  status: "match" | "mismatch" | "acknowledged" | "pending";
  diffs: { symbol: string; security_id: string; local_qty: number; broker_qty: number; delta: number }[];
  unknown_open_orders?: { order_id: string; status: string }[];
  checked_at: string | null;
  age_s?: number;
  stale: boolean;
  acknowledged_by?: string | null;
}

// ---- system ---------------------------------------------------------------

interface SystemStatus {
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

interface CoverageCell {
  symbol: string;
  timeframe: string;
  first_ts: string | null;
  last_ts: string | null;
  bar_count: number;
  updated_at?: string;
}

interface CoverageResp {
  source: "table" | "scan";
  generated_at: string;
  cells: CoverageCell[];
}

export interface IngestBody {
  symbols: { symbol: string; segment?: string; instrument?: string; security_id?: string }[];
  timeframe: string;
  from: string;
  to: string;
  on_gap?: "fill" | "skip";
}

interface Candle {
  ts: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: number;
}

interface Gap {
  symbol: string;
  timeframe: string;
  kind: "missing_day" | "intraday";
  gap_start: string;
  gap_end: string;
  missing_bars: number;
}

interface QualityFinding {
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

interface IpStatus {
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

interface WatchlistSummary {
  watchlist_id: string;
  name: string;
  item_count: number;
  created_at: string;
  updated_at: string;
}

interface WatchlistItem {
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

interface WatchlistDetail extends WatchlistSummary {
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

// ---- LIB (M29/M30): strategy library + §6.2 gate batches ---------------------------------------------------------

export interface GateCheck {
  value: number | string | null;
  passed: boolean | null;
  label?: string;
  threshold?: string;
  note?: string;
}

export interface LibraryLineRun {
  run_id: number;
  batch_id: number;
  status: GateRunStatus;
  verdict: string | null;
  checks: Record<string, GateCheck> | null;
  selected: Record<string, unknown> | null;
  trials: number | null;
  finished_at: string | null;
  error: string | null;
  source: string;
  imported: boolean;
}

export interface LibraryCoverage {
  kind: "option_legs" | "signal" | "symbols" | "unknown";
  pct?: number | null;
  have?: number;
  total?: number;
  report?: string | null;
  note: string;
}

export interface LibraryLine {
  key: string;
  label: string;
  gated: boolean;
  run: LibraryLineRun | null;
  coverage: LibraryCoverage;
  /** M31.2: the §6.3 hold-out run of this line, and whether it may start. */
  holdout?: LibraryLineRun | null;
  holdout_ready?: { ok: boolean; why: string };
  /** M31.3: whether the line may create its paper deployment (after a passed hold-out), and the open one. */
  paper?: { ok: boolean; why: string; deployment_id: string | null };
}

export interface LibraryPrereg {
  id: string;
  holdout_start: string | null;
  sleeve: "equity" | "fno" | null;
  grid_points: number | null;
  hash: string | null;
  version_matches: boolean | null;
  error: string | null;
}

export interface LibraryRow {
  strategy_id: string;
  name: string;
  version: string | null;
  summary: string;
  plugin_missing: boolean;
  prereg: LibraryPrereg | null;
  trials: number;
  gate: { status: string; latest: Record<string, unknown> | null } | null;
  promotion: { passed: boolean } & Record<string, unknown>;
  stage: string;
  instrument: string | null;
  lines: LibraryLine[];
}

export type GateRunStatus = "queued" | "running" | "done" | "refused" | "failed" | "cancelled";

export interface GateRunSummary {
  id: number;
  strategy_id: string;
  prereg: string;
  underlying: string;
  status: GateRunStatus;
  verdict: string | null;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  report_path: string | null;
}

export interface GateBatch {
  batch_id: number;
  id: number;
  created_at: string;
  requested_by: string;
  strategy_ids: string[];
  settings: Record<string, unknown>;
  settings_hash: string;
  status: "queued" | "running" | "done" | "failed" | "cancelling" | "cancelled";
  job_id: string | null;
  finished_at: string | null;
  error: string | null;
  runs: GateRunSummary[];
}

export interface GateEstimate {
  strategy_id: string;
  prereg: string;
  underlying: string;
  grid_points: number;
  engine_runs: number;
  full_window_runs: number;
  est_seconds: number | null;
  data_gap: string | null;
}

export interface GateFold {
  index: number;
  train_start: string;
  train_end: string;
  test_start: string;
  test_end: string;
  params: Record<string, unknown>;
  is_sharpe: number;
  oos_sharpe: number;
}

export interface GateGridPoint {
  params: Record<string, unknown>;
  sharpe: number;
  return_pct?: number;
  max_dd_pct?: number;
  trades?: number;
}

export interface GateRunDetail extends GateRunSummary {
  batch_id: number;
  checks: Record<string, GateCheck> | null;
  metrics: {
    selected?: Record<string, unknown> | null;
    trials?: number | null;
    missing_symbols?: number | null;
    folds?: GateFold[] | null;
    grid?: GateGridPoint[] | null;
    oos_equity?: [string, number][] | null;
    warnings?: string[] | null;
    costs?: { trades: number; gross_pnl: number; costs: number; net_pnl: number } | null;
    imported_from?: string;
    holdout?: boolean;
    window?: string;
    return_pct?: number;
  } | null;
  report_markdown: string | null;
  trades: Record<string, string | number | null>[] | null;
  trades_total: number | null;
  prereg_markdown: string | null;
  ledger: { date: string; prereg: string; run: string; config: string; what_changed: string; window: string; result: string; decision: string }[];
  backtest_config: BacktestDetail["config"] | null;
  backtest_config_error: string | null;
}

// ---- SYN-* (M32): background data sync and provisional live capture ----
export type SyncState = "off" | "current" | "syncing" | "paused" | "waiting_token" | "cooldown" | "budget_exhausted" | "error";
export type SyncTaskState = "queued" | "leased" | "done" | "failed" | "waiting_token" | "cancelled";

export interface LiveCaptureStatus {
  running: boolean;
  day?: string;
  feed?: string | null;
  connected?: boolean;
  instruments?: number;
  seen?: number;
  last_bar?: string | null;
  late_ticks?: number;
  last_refresh?: Record<string, unknown> | null;
}

export interface SyncTimeframe {
  tf: string;
  series: number;
  last_official: string | null;
  open: number;
  failed: number;
  done_today: number;
}

export interface SyncStatus {
  state: SyncState;
  enabled: boolean;
  live_capture: boolean;
  paused: boolean;
  leader: string | null;
  tasks: Record<SyncTaskState, number>;
  progress: { done_today: number; open: number; total: number };
  budget: { used: number; allotment: number; left: number; day: string | null };
  cooldown_until: string | null;
  cooldown_reason: string | null;
  last_eod_date: string | null;
  last_universe_refresh: string | null;
  last_run: { trigger: string; started_at: string; finished_at: string | null; planned: number; done: number; failed: number; state: string; note: string | null } | null;
  live: LiveCaptureStatus;
  timeframes: SyncTimeframe[];
  rebases: { id: number; symbol: string; tf: string; state: SyncTaskState; updated_at: string }[];
  provisional_days: { day: string; series: number; bars: number; official_failed: number; gaps: number }[];
  agreement: {
    day: string; series: number; both_bars: number; close_within_tick: number; live_bars: number; official_bars: number;
    live_volume: number; official_volume: number; close_match_pct: number | null; volume_ratio: number | null;
  }[];
}

export interface DataSyncSettings {
  enabled: boolean;
  live_capture: boolean;
  eod_ready_time: string;
  intraday_gap_fill: boolean;
  fno_same_day: boolean;
  ltt_epoch: "ist_as_utc" | "utc";
  background_rate: number;
  daily_allotment: number;
  live_universe: string;
  timeframes: ("daily" | "5m" | "1m")[];
  backfill_cap: number;
}

export interface SyncTask {
  id: number;
  security_id: string;
  symbol: string;
  segment: string;
  instrument: string | null;
  tf: string;
  window_start: string;
  window_end: string;
  kind: "increment" | "rebase" | "backfill";
  priority: number;
  state: SyncTaskState;
  attempts: number;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface LiveBar {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  source: "official" | "intraday_fetch" | "ws";
  provisional: boolean;
  gap_before: boolean;
  official_failed: boolean;
}

// ---- M33 data command console (CMD-*) -------------------------------------------------------------------------
export type CommandArgKind = "str" | "int" | "float" | "bool" | "date" | "choice";
export interface CommandArg {
  name: string; flag: string | null; kind: CommandArgKind; help: string; choices: string[] | null;
  default: unknown; required: boolean; multiple: boolean; positional: boolean; min: number | null; max: number | null;
}
export interface CommandLastRun {
  started_at: string | null; ended_at: string | null; exit_code: number | null; state: string;
  source: "ledger" | "dashboard"; job_id: string | null;
}
export interface DataCommand {
  name: string; help: string; group: string; source: "Dhan" | "NSE" | "local"; duration: string; automated: string;
  needs_token: boolean; lock: "bulk" | "nightly" | null; read_only: boolean; market_hours: boolean;
  market_hours_when: Record<string, string[]> | null; risk: "safe" | "confirm"; risk_when: Record<string, string[]> | null;
  dry_run: boolean; args: CommandArg[]; last_run: CommandLastRun | null; active_job: string | null;
}
export interface RecipeStep { command: string; fields: Record<string, unknown>; when_file: string | null }
export interface DataRecipe {
  name: string; help: string; duration: string; report: string | null; steps: RecipeStep[]; risky: boolean;
  last_run: CommandLastRun | null; active_job: string | null;
}
export interface CommandContext {
  market_open: boolean; nightly_running: boolean; bulk_lock_holder: string | null;
  token: { configured?: boolean; valid?: boolean | null; expires_at?: string | null; hours_left?: number | null };
  active: Record<string, string>;
}
export interface DataCommandsResp {
  groups: string[]; commands: DataCommand[]; recipes: DataRecipe[]; excluded: { name: string; reason: string }[];
  context: CommandContext;
}
export interface LedgerRow {
  id: number; command: string; started_at: string; ended_at: string | null; exit_code: number | null;
  requests: number; written: number; skipped: number; failed: number; holes: number; error?: string | null;
}
export interface CommandRun {
  job_id: string; command: string; recipe: boolean; argv: string[][]; preview: string[];
  fields: Record<string, unknown> | null; risky: boolean;
  status: "queued" | "running" | "completed" | "failed" | "cancelled" | "interrupted";
  progress: number; created_at: string; finished_at: string | null; error: string | null; cancel_requested: boolean;
  exit_code: number | null; meaning: string | null;
  summary: { requests: number; written: number; skipped: number; failed: number; holes: number } | null;
  steps: { argv: string[]; pid: number | null; exit_code: number; started_at: string; ended_at: string }[] | null;
  log_file: string | null; pid: number | null; ledger?: LedgerRow[];
  log?: { offset: number; next_offset: number; size: number; truncated: boolean; text: string };
}
export interface DataMetrics {
  window_days: number; since: string;
  by_command: { command: string; runs: number; failed_runs: number; requests: number; written: number; failed_items: number;
    last_exit_code: number | null; last_started_at: string | null; avg_seconds: number | null }[];
  totals: { runs: number; failed_runs: number; requests: number; written: number; failed_items: number };
}

export const v1 = {
  // MKT
  marketIndices: () => req<IndicesResp>("/api/v1/market/indices"),
  status: () => req<SystemStatus>("/api/v1/system/status"),
  jobs: (params: { status?: string; kind?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<JobV1>>(`/api/v1/system/jobs${qs(params)}`),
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
  putCredentials: (body: components["schemas"]["CredentialsRequest"]) =>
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

  // DEP (paper) — mutations carry an Idempotency-Key (API_SPEC §1)
  deployments: (params: { mode?: string; state?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<DeploymentV1>>(`/api/v1/deployments${qs(params)}`),
  createDeployment: (body: DeploymentCreateBody) =>
    req<DeploymentV1>("/api/v1/deployments", { method: "POST", body: JSON.stringify(body) }),
  liveConfirmation: (id: string, typed: string) =>
    req<{ confirm_token: string; expires_in_s: number; expires_at: string }>(
      `/api/v1/deployments/${encodeURIComponent(id)}/confirmations`,
      { method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({ typed }) },
    ),
  deploymentAction: (id: string, action: "start" | "pause" | "stop", body: Record<string, unknown> = {}) =>
    req<DeploymentV1>(`/api/v1/deployments/${encodeURIComponent(id)}/${action}`, {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify(body),
    }),
  setSizeFactor: (id: string, sizeFactor: number, reason: string) =>
    req<DeploymentV1>(`/api/v1/deployments/${encodeURIComponent(id)}/size`, {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ size_factor: sizeFactor, reason }),
    }),
  deploymentPreflight: (id: string) =>
    req<PreflightResp>(`/api/v1/deployments/${encodeURIComponent(id)}/preflight`),
  deploymentOrders: (id: string, params: { limit?: number; cursor?: string } = {}) =>
    req<Page<DeploymentOrder>>(`/api/v1/deployments/${encodeURIComponent(id)}/orders${qs(params)}`),
  deploymentPositions: (id: string) =>
    req<Page<DeploymentPosition>>(`/api/v1/deployments/${encodeURIComponent(id)}/positions`),
  deploymentStructures: (id: string) =>
    req<{ items: DeploymentStructure[] }>(`/api/v1/deployments/${encodeURIComponent(id)}/structures`),
  flattenStructure: (id: string, groupId: string) =>
    req<{ group_id: string; symbols: string[] }>(
      `/api/v1/deployments/${encodeURIComponent(id)}/structures/${encodeURIComponent(groupId)}/flatten`,
      { method: "POST" },
    ),
  deploymentPnl: (id: string, params: { since?: string; series?: boolean } = {}) =>
    req<PnlResp>(
      `/api/v1/deployments/${encodeURIComponent(id)}/pnl${qs({
        since: params.since,
        series: params.series === undefined ? undefined : String(params.series),
      })}`,
    ),
  deploymentLogs: (id: string, params: { level?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<LogRow>>(`/api/v1/deployments/${encodeURIComponent(id)}/logs${qs(params)}`),

  // RSK
  riskLimits: () => req<RiskLimitsResp>("/api/v1/risk/limits"),
  riskDaily: () => req<DailyRiskResp>("/api/v1/risk/daily"),
  riskBreakers: () => req<{ items: DrawdownBreaker[] }>("/api/v1/risk/breakers"),
  releaseBreaker: (scope: string, body: { typed: string; reason: string }) =>
    req<DrawdownBreaker>(`/api/v1/risk/breakers/${encodeURIComponent(scope)}/release`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  putRiskLimits: (body: Record<string, string | number | null>) =>
    req<RiskLimitsResp>("/api/v1/risk/limits", { method: "PUT", body: JSON.stringify(body) }),
  engageKillSwitch: (reason: string, opts: { layers?: number[]; confirm?: string } = {}) =>
    req<{ kill_switch: KillSwitchState }>("/api/v1/risk/kill-switch/engage", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ reason, ...opts }),
    }),
  releaseKillSwitch: (reason: string, confirm?: string) =>
    req<{ kill_switch: KillSwitchState }>("/api/v1/risk/kill-switch/release", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ reason, ...(confirm ? { confirm } : {}) }),
    }),
  riskEvents: (params: { type?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<RiskEvent>>(`/api/v1/risk/events${qs(params)}`),

  // STR / BT
  strategies: () => req<Page<StrategySummary>>("/api/v1/strategies"),
  strategySchema: (id: string) => req<StrategySchemaResp>(`/api/v1/strategies/${encodeURIComponent(id)}/schema`),
  researchPreregs: () => req<PipelineData>("/api/v1/research/preregs"),
  researchLedger: (prereg?: string) => req<LedgerView>(`/api/v1/research/ledger${qs({ prereg })}`),
  researchReport: (name: string) => req<DocHtml>(`/api/v1/research/reports/${encodeURIComponent(name)}`),
  researchPreregDoc: (id: string) => req<DocHtml>(`/api/v1/research/preregs/${encodeURIComponent(id)}/document`),
  fnoChecks: () => req<FnoChecks>("/api/v1/fno/checks"),
  events: () => req<{ items: EventRow[]; types: string[]; used_by: string[] }>("/api/v1/data/events"),
  putEvents: (items: EventRow[]) =>
    req<{ items: EventRow[]; types: string[]; used_by: string[] }>("/api/v1/data/events", { method: "PUT", body: JSON.stringify({ items }) }),
  parseEvents: (csv: string) => req<{ items: EventRow[] }>("/api/v1/data/events/parse", { method: "POST", body: JSON.stringify({ csv }) }),
  dataHealth: () => req<DataHealth>("/api/v1/data/health"),
  dataMetrics: (days = 7) => req<DataMetrics>(`/api/v1/data/metrics${qs({ days })}`),
  dataCommands: () => req<DataCommandsResp>("/api/v1/data/commands"),
  runDataCommand: (name: string, body: { fields: Record<string, unknown>; confirm?: string }) =>
    req<CommandRun>(`/api/v1/data/commands/${encodeURIComponent(name)}/runs`, {
      method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify(body),
    }),
  runDataRecipe: (name: string, confirm?: string) =>
    req<CommandRun>(`/api/v1/data/recipes/${encodeURIComponent(name)}/runs`, {
      method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify(confirm ? { confirm } : {}),
    }),
  dataCommandRuns: (params: { command?: string; state?: string; limit?: number } = {}) =>
    req<{ items: CommandRun[]; ledger: LedgerRow[] }>(`/api/v1/data/commands/runs${qs(params)}`),
  dataCommandRun: (id: string) => req<CommandRun>(`/api/v1/data/commands/runs/${encodeURIComponent(id)}`),
  cancelDataCommandRun: (id: string) =>
    req<CommandRun>(`/api/v1/data/commands/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  dataHealthDetail: (dataset: string, days = 60) => req<DatasetDetail>(`/api/v1/data/health/${encodeURIComponent(dataset)}${qs({ days })}`),
  nifty500History: (date?: string) =>
    req<Nifty500HistoryResp>(`/api/v1/data/nifty500/history${qs({ date })}`),
  dataReport: async (name: string): Promise<string> => {
    const res = await fetch(`/api/v1/data/reports/${encodeURIComponent(name)}`);
    if (!res.ok) throw new Error(`report ${name}: HTTP ${res.status}`);
    return res.text();
  },
  marketSession: (date?: string) => req<CalendarDay & { state: string | null }>(`/api/v1/market/session${qs({ date })}`),
  researchBinding: (strategyId: string) => req<PreregBinding>(`/api/v1/research/binding${qs({ strategy_id: strategyId })}`),
  trialPreview: (kind: "backtest" | "research", request: unknown) =>
    req<TrialPreview>("/api/v1/research/trial-preview", { method: "POST", body: JSON.stringify({ kind, request }) }),
  runBacktest: (body: BacktestBody) =>
    req<{ run_id: string; job_id: string; queue_position: number; holdout_read?: boolean }>("/api/v1/backtests", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  backtests: (params: { strategy?: string; status?: string; from?: string; to?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<BacktestRunRow>>(`/api/v1/backtests${qs(params)}`),
  backtest: (id: string) => req<BacktestDetail>(`/api/v1/backtests/${encodeURIComponent(id)}`),
  backtestAnalytics: (id: string, window = 63) =>
    req<BacktestAnalytics>(`/api/v1/backtests/${encodeURIComponent(id)}/analytics?window=${window}`),
  deploymentDrift: (id: string, runId: string) =>
    req<DriftReport>(`/api/v1/deployments/${encodeURIComponent(id)}/drift?run_id=${encodeURIComponent(runId)}`),
  corporateActions: (symbol?: string) =>
    req<{ items: CorporateAction[] }>(`/api/v1/market-data/corporate-actions${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`),
  addCorporateAction: (b: { symbol: string; ex_date: string; kind: string; factor: number; note?: string }) =>
    req<CorporateAction>("/api/v1/market-data/corporate-actions", { method: "POST", body: JSON.stringify(b) }),
  deleteCorporateAction: (id: string) => req<void>(`/api/v1/market-data/corporate-actions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  volumeAnomalies: (symbol: string) =>
    req<{ symbol: string; items: VolumeAnomaly[] }>(`/api/v1/market-data/volume-anomalies?symbol=${encodeURIComponent(symbol)}`),
  universes: () => req<{ items: UniverseSummary[] }>("/api/v1/universes"),
  universe: (name: string) => req<{ name: string; rows: { symbol: string; valid_from: string; valid_to: string }[]; read_only: boolean; generated_by: string | null; content_hash: string | null }>(`/api/v1/universes/${encodeURIComponent(name)}`),
  saveUniverse: (name: string, csv: string) =>
    req<UniverseSummary>(`/api/v1/universes/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ csv }) }),
  deleteUniverse: (name: string) => req<void>(`/api/v1/universes/${encodeURIComponent(name)}`, { method: "DELETE" }),
  scanUniverse: (p: { symbols: string; as_of?: string; name?: string; min_adv_inr?: number; min_price?: number; window?: number }) =>
    req<{ as_of: string; items: ScanRow[]; n_eligible: number }>(
      `/api/v1/universes/scan?${new URLSearchParams(Object.entries(p).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)])).toString()}`,
    ),
  syncFnoReference: () => req<FnoSyncResult>("/api/v1/fno/reference/sync-from-dhan", { method: "POST" }),
  lotSizes: (symbol?: string) => req<{ items: LotSizeRow[] }>(`/api/v1/fno/lot-sizes${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`),
  putLotSize: (b: { symbol: string; effective_from: string; lot_size: number; verified: boolean; note: string }) =>
    req<LotSizeRow>("/api/v1/fno/lot-sizes", { method: "PUT", body: JSON.stringify(b) }),
  deleteLotSize: (symbol: string, effective_from: string) =>
    req<void>(`/api/v1/fno/lot-sizes?symbol=${encodeURIComponent(symbol)}&effective_from=${effective_from}`, { method: "DELETE" }),
  expiryRules: () => req<{ items: ExpiryRuleRow[] }>("/api/v1/fno/expiry-rules"),
  putExpiryRule: (b: { underlying: string; kind: string; effective_from: string; weekday: number; verified: boolean }) =>
    req<ExpiryRuleRow>("/api/v1/fno/expiry-rules", { method: "PUT", body: JSON.stringify(b) }),
  deleteExpiryRule: (underlying: string, kind: string, effective_from: string) =>
    req<void>(`/api/v1/fno/expiry-rules?underlying=${encodeURIComponent(underlying)}&kind=${kind}&effective_from=${effective_from}`, { method: "DELETE" }),
  expiries: (underlying: string, kind: string, start: string, end: string) =>
    req<{ items: string[] }>(`/api/v1/fno/expiries?underlying=${encodeURIComponent(underlying)}&kind=${kind}&start=${start}&end=${end}`),
  scaffoldPreview: (name: string, kind: string) =>
    req<ScaffoldPreview>("/api/v1/strategies/scaffold", { method: "POST", body: JSON.stringify({ name, kind }) }),
  report: (period: string, date?: string) => req<ReportData>(`/api/v1/reports?period=${period}${date ? `&date=${date}` : ""}`),
  sendReport: (period: string, date?: string) => req<{ queued: boolean; subject: string }>(`/api/v1/reports/send?period=${period}${date ? `&date=${date}` : ""}`, { method: "POST" }),
  runResearch: (body: ResearchBody) =>
    req<{ run_id: string; job_id: string; holdout_read?: boolean }>("/api/v1/research", { method: "POST", body: JSON.stringify(body) }),
  researchList: () => req<{ items: ResearchRow[] }>("/api/v1/research"),
  research: (id: string) => req<ResearchResult>(`/api/v1/research/${encodeURIComponent(id)}`),
  deleteResearch: (id: string) => req<void>(`/api/v1/research/${encodeURIComponent(id)}`, { method: "DELETE" }),
  monteCarlo: (id: string, body: { method: string; source: string; n_sims: number; seed?: number }) =>
    req<MonteCarloResult>(`/api/v1/backtests/${encodeURIComponent(id)}/monte-carlo`, { method: "POST", body: JSON.stringify(body) }),
  backtestMetrics: (id: string) => req<BacktestMetricsResp>(`/api/v1/backtests/${encodeURIComponent(id)}/metrics`),
  backtestEquity: (id: string) =>
    req<Page<{ ts: string; equity: number }>>(`/api/v1/backtests/${encodeURIComponent(id)}/equity?limit=5000`),
  backtestTrades: (id: string, params: { limit?: number; cursor?: string } = {}) =>
    req<Page<Record<string, unknown>>>(`/api/v1/backtests/${encodeURIComponent(id)}/trades${qs({ limit: 500, ...params })}`),
  compareBacktests: (ids: string[]) =>
    req<{ items: { run_id: string; config: BacktestDetail["config"]; metrics: Record<string, unknown> }[] }>(
      `/api/v1/backtests/compare?ids=${ids.map(encodeURIComponent).join(",")}`,
    ),
  deleteBacktest: (id: string) => req<void>(`/api/v1/backtests/${encodeURIComponent(id)}`, { method: "DELETE" }),
  backtestExportUrl: (id: string, what: "trades" | "equity" | "metrics") =>
    `/api/v1/backtests/${encodeURIComponent(id)}/export?what=${what}`,

  // SET / ALR
  settings: () => req<SettingsResp>("/api/v1/settings"),
  putSettings: (body: Record<string, unknown>) =>
    req<SettingsResp>("/api/v1/settings", { method: "PUT", body: JSON.stringify(body) }),
  costModel: () => req<CostModelResp>("/api/v1/settings/cost-model"),
  putCostSegment: (segment: string, fields: Record<string, number>) =>
    req<CostModelResp>(`/api/v1/settings/cost-model/${encodeURIComponent(segment)}`, { method: "PUT", body: JSON.stringify({ fields }) }),
  resetCostSegment: (segment: string) =>
    req<CostModelResp>(`/api/v1/settings/cost-model/${encodeURIComponent(segment)}`, { method: "DELETE" }),
  alertConfig: () => req<AlertConfig>("/api/v1/settings/alerts"),
  putAlertConfig: (body: Record<string, unknown>) =>
    req<AlertConfig>("/api/v1/settings/alerts", { method: "PUT", body: JSON.stringify(body) }),
  testAlert: (recipient?: string) =>
    req<{ job_id: string }>("/api/v1/settings/alerts/test", { method: "POST", body: JSON.stringify(recipient ? { recipient } : {}) }),
  alerts: (params: { status?: string; severity?: string; limit?: number; cursor?: string } = {}) =>
    req<Page<AlertRow>>(`/api/v1/alerts${qs(params)}`),

  // ORD
  ordersCount: (params: Record<string, string | number | undefined> = {}) =>
    req<{ count: number; rejected: number }>(`/api/v1/orders/count${qs(params)}`),
  orders: (params: Record<string, string | number | undefined> = {}) => req<Page<OrderRow>>(`/api/v1/orders${qs(params)}`),
  order: (id: string) => req<OrderDetail>(`/api/v1/orders/${encodeURIComponent(id)}`),
  cancelOrder: (id: string) =>
    req<OrderDetail>(`/api/v1/orders/${encodeURIComponent(id)}/cancel`, {
      method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: "{}",
    }),
  flatten: (position_ids: string[], confirm: string) =>
    req<{ job_id: string }>("/api/v1/positions/flatten", {
      method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({ position_ids, confirm }),
    }),

  // STR presets + promotion
  presets: (sid: string) => req<Page<PresetRow>>(`/api/v1/strategies/${encodeURIComponent(sid)}/presets`),
  createPreset: (sid: string, name: string, params: Record<string, unknown>) =>
    req<PresetRow>(`/api/v1/strategies/${encodeURIComponent(sid)}/presets`, { method: "POST", body: JSON.stringify({ name, params }) }),
  updatePreset: (sid: string, pid: string, body: { name?: string; params?: Record<string, unknown> }) =>
    req<PresetRow>(`/api/v1/strategies/${encodeURIComponent(sid)}/presets/${pid}`, { method: "PUT", body: JSON.stringify(body) }),
  deletePreset: (sid: string, pid: string) =>
    req<void>(`/api/v1/strategies/${encodeURIComponent(sid)}/presets/${pid}`, { method: "DELETE" }),
  promotion: (sid: string) => req<PromotionStatus>(`/api/v1/strategies/${encodeURIComponent(sid)}/promotion`),
  promotionBaseline: (sid: string) =>
    req<{ items: { deployment_id: string; queued: boolean; run_id?: string; why?: string }[] }>(
      `/api/v1/strategies/${encodeURIComponent(sid)}/promotion/baseline`, { method: "POST" }),
  promotionReview: (sid: string, body: { decision: "approve" | "reject"; reviewer: string; notes: string; drift_explanation?: string }) =>
    req<PromotionStatus>(`/api/v1/strategies/${encodeURIComponent(sid)}/promotion/review`, { method: "POST", body: JSON.stringify(body) }),

  // live reconciliation
  reconciliation: () => req<ReconciliationState>("/api/v1/broker/reconciliation"),
  runReconciliation: () => req<ReconciliationState>("/api/v1/broker/reconciliation/run", { method: "POST", body: "{}" }),
  acknowledgeReconciliation: (actor: string, note: string) =>
    req<ReconciliationState>("/api/v1/broker/reconciliation/acknowledge", { method: "POST", body: JSON.stringify({ actor, note }) }),

  // LIB (M29/M30) — batch mutations carry an Idempotency-Key
  library: () => req<{ items: LibraryRow[]; trials_total: number }>("/api/v1/library"),
  libraryEstimate: (ids: string[]) =>
    req<{ items: GateEstimate[] }>(`/api/v1/library/estimate${qs({ strategy_ids: ids.join(",") })}`),
  libraryBatches: (limit = 20) => req<{ items: GateBatch[] }>(`/api/v1/library/batches${qs({ limit })}`),
  libraryBatch: (id: number) => req<GateBatch>(`/api/v1/library/batches/${id}`),
  startLibraryBatch: (strategy_ids: string[], key: string) =>
    req<GateBatch & { job_id: string }>("/api/v1/library/batches", {
      method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ strategy_ids }),
    }),
  cancelLibraryBatch: (id: number) => req<GateBatch>(`/api/v1/library/batches/${id}/cancel`, { method: "POST", body: "{}" }),
  resumeLibraryBatch: (id: number, key: string) =>
    req<GateBatch & { job_id: string }>(`/api/v1/library/batches/${id}/resume`, {
      method: "POST", headers: { "Idempotency-Key": key }, body: "{}",
    }),
  libraryRun: (id: number) => req<GateRunDetail>(`/api/v1/library/runs/${id}`),
  createGatedPaper: (strategy_id: string, underlying: string, key: string) =>
    req<DeploymentV1>("/api/v1/library/paper", {
      method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ strategy_id, underlying: underlying || null }),
    }),
  startHoldout: (strategy_id: string, underlying: string, key: string) =>
    req<GateBatch & { job_id: string; run_id: number }>("/api/v1/library/holdout", {
      method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ strategy_id, underlying: underlying || null }),
    }),

  // MD
  coverage: (params: { source?: "table" | "scan"; timeframe?: string; symbol?: string } = {}) =>
    req<CoverageResp>(`/api/v1/market-data/coverage${qs(params)}`),
  ingest: (body: IngestBody) =>
    req<{ job_id: string; status: string; fingerprint: string; submitted_at: string }>("/api/v1/market-data/ingest", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  dataSync: () => req<SyncStatus>("/api/v1/data/sync"),
  dataSyncRun: () =>
    req<{ mode: "planned" | "started"; leader: string }>("/api/v1/data/sync/run", {
      method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() },
    }),
  dataSyncPause: () =>
    req<{ paused: boolean }>("/api/v1/data/sync/pause", { method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() } }),
  dataSyncResume: () =>
    req<{ paused: boolean }>("/api/v1/data/sync/resume", { method: "POST", headers: { "Idempotency-Key": crypto.randomUUID() } }),
  dataSyncSettings: () => req<{ settings: DataSyncSettings; defaults: DataSyncSettings }>("/api/v1/settings/data-sync"),
  putDataSyncSettings: (body: Partial<DataSyncSettings>) =>
    req<{ settings: DataSyncSettings; defaults: DataSyncSettings }>("/api/v1/settings/data-sync", {
      method: "PUT", body: JSON.stringify(body),
    }),
  dataSyncTasks: (params: { state?: SyncTaskState; limit?: number } = {}) =>
    req<{ items: SyncTask[] }>(`/api/v1/data/sync/tasks${qs(params)}`),
  dataSyncRetry: (id: number) =>
    req<{ id: number; state: "queued" }>(`/api/v1/data/sync/tasks/${id}/retry`, { method: "POST" }),
  liveBars: (params: { symbol: string; from?: string }) =>
    req<{ symbol: string; security_id: string; items: LiveBar[] }>(`/api/v1/data/live/bars${qs(params)}`),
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
