export type WorkspaceId =
  | "F1_FLEET"
  | "F2_STRATEGY"
  | "F3_MARKETS"
  | "F4_BACKTEST"
  | "F5_BLOTTER"
  | "F6_DATA"
  | "F7_LOGS";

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
  max_notional_per_trade: number | null;
  max_loss_per_day_inr: number | null;
  max_positions: number | null;
  max_order_qty: number | null;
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
}

export interface DepthLevel {
  price: number;
  quantity: number;
  orders?: number;
}

export interface MarketQuote {
  symbol: string;
  segment: string;
  security_id: string;
  instrument: string;
  ltp: number | null;
  open: number | null;
  high: number | null;
  low: number | null;
  prev_close: number | null;
  change: number | null;
  change_pct: number | null;
  volume: number | null;
  oi: number | null;
  upper_circuit: number | null;
  lower_circuit: number | null;
  best_bid: number | null;
  best_ask: number | null;
  depth: { buy: DepthLevel[]; sell: DepthLevel[] };
  ts?: string;
}

export interface OptionLeg {
  security_id: string;
  symbol: string;
  ltp: number | null;
  volume: number | null;
  oi: number;
  oi_change: number | null;
  bid: number | null;
  ask: number | null;
  iv: number | null;
}

export interface OptionChainResponse {
  underlying: string;
  spot_ltp?: number | null;
  atm_strike?: number;
  selected_expiry?: string;
  expiries?: string[];
  pcr?: number | null;
  max_pain?: number | null;
  total_ce_oi?: number;
  total_pe_oi?: number;
  strikes?: { strike: number; ce: OptionLeg | null; pe: OptionLeg | null }[];
  ts?: string;
  error: string | null;
}

export interface DhanAccountSnapshot {
  connected: boolean;
  error: string | null;
  funds: Record<string, unknown>;
  positions: Record<string, unknown>[];
  holdings: Record<string, unknown>[];
  orders: Record<string, unknown>[];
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
  total_costs_inr?: number;
  alpha_annual_pct?: number | null;
  beta?: number | null;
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
