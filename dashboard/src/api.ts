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
  profit_factor: number;
  expectancy_inr: number;
  n_trades: number;
  avg_holding_days: number;
  exposure_pct: number;
}

export interface JournalState {
  trades: Trade[];
  fills: Record<string, unknown>[];
  orders: Record<string, unknown>[];
  daily_pnl: { exit_ts?: string; net_pnl: number }[];
  counts: { trades: number; fills: number; orders: number };
}

export interface Status {
  last_trade_ts: string | null;
  n_trades: number;
  data_latest: Record<string, string>;
  rejections: number;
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
  comparison: () => getJSON<(Summary & { strategy: string; score: number })[]>("/api/comparison"),
  journalTrades: () => getJSON<Trade[]>("/api/journal/trades"),
  journalState: () => getJSON<JournalState>("/api/journal/state"),
  status: () => getJSON<Status>("/api/status"),
};

/** Null-safe fixed formatting — JSON nulls from the API must not crash render. */
export function fmt(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toFixed(digits);
}
