export interface Trade {
  symbol: string;
  tag: string;
  side: string;
  quantity: number;
  entry_price: number;
  exit_price: number;
  entry_ts: string;
  exit_ts: string;
  gross_pnl: number;
  costs: number;
  net_pnl: number;
  reason: string;
  mode?: string;
}

export interface EquityPoint {
  timestamp: string;
  equity: number;
}

export interface Summary {
  total_return_pct: number;
  cagr_pct: number;
  sharpe: number;
  sortino: number;
  max_drawdown_pct: number;
  max_drawdown_inr: number;
  win_rate_pct: number;
  profit_factor: number | null;
  expectancy_inr: number;
  n_trades: number;
  avg_holding_days: number;
  exposure_pct: number;
  calmar_ratio?: number;
  annualized_vol_pct?: number;
  avg_win_inr?: number;
  avg_loss_inr?: number;
  payoff_ratio?: number | null;
  recovery_factor?: number;
  max_consec_wins?: number;
  max_consec_losses?: number;
  total_costs_inr?: number;
  alpha_annual_pct?: number | null;
  beta?: number | null;
}

export interface ComparisonRow extends Summary {
  strategy: string;
  years?: number;
  score: number;
}

export interface StrategyScenario {
  config_file: string;
  strategy: string;
  mode: string;
  timeframe: string;
  capital: number;
  bar_interval_min: number;
  entry_start: string;
  entry_end: string;
  square_off: string;
  allow_overnight: boolean;
  max_notional_per_trade: number | null;
  max_positions: number | null;
  symbols: {
    symbol: string;
    segment: string;
    instrument: string;
    lot_size: number;
    margin_pct: number;
  }[];
  params: Record<string, unknown>;
}

export interface FillRecord {
  ts?: string;
  strategy?: string;
  mode?: string;
  symbol?: string;
  side?: string;
  quantity?: number;
  price?: number;
  costs?: number;
  tag?: string;
  reason?: string;
}

export interface OrderRecord {
  ts?: string;
  strategy?: string;
  mode?: string;
  symbol?: string;
  side?: string;
  quantity?: number;
  order_type?: string;
  status?: string;
  order_id?: string;
  reason?: string;
}

export interface JournalState {
  trades: Trade[];
  fills: FillRecord[];
  orders: OrderRecord[];
  daily_pnl: { exit_ts?: string; net_pnl: number }[];
  counts: { trades: number; fills: number; orders: number };
}

export interface Status {
  last_trade_ts: string | null;
  n_trades: number;
  data_latest: Record<string, string>;
  rejections: number;
  recent_rejections?: OrderRecord[];
}

async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json() as Promise<T>;
}

export const api = {
  listBacktests: () => getJSON<string[]>("/api/backtests"),
  trades: (name: string) => getJSON<Trade[]>(`/api/backtests/${name}/trades`),
  equity: (name: string) => getJSON<EquityPoint[]>(`/api/backtests/${name}/equity`),
  summary: (name: string) => getJSON<Summary>(`/api/backtests/${name}/summary`),
  comparison: () => getJSON<ComparisonRow[]>("/api/comparison"),
  strategies: () => getJSON<StrategyScenario[]>("/api/strategies"),
  journalTrades: () => getJSON<Trade[]>("/api/journal/trades"),
  journalState: () => getJSON<JournalState>("/api/journal/state"),
  status: () => getJSON<Status>("/api/status"),
};

/** Null-safe fixed formatting — JSON nulls from the API must not crash render. */
export function fmt(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toFixed(digits);
}
