/** Parameter-search types for the Research workspace (server: services/research.py, research/optimizer.py). */

export interface RangeRow {
  include: boolean;
  min: string;
  max: string;
  step: string;
  /** enum / boolean params search a fixed list of values instead of a numeric range */
  values?: unknown[];
}

export type RangeRows = Record<string, RangeRow>;
export type RangeSpec = { min: number; max: number; step: number } | { values: unknown[] };

export interface Significance {
  deflated_sharpe: number;
  pbo: number | null;
  plateau_score: number | null;
}
