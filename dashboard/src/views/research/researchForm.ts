import type { JsonSchemaProp } from "../../api/v1";

/** Parameter-search form helpers for the Research workspace (server: services/research.py, research/optimizer.py). */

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

const searchable = (p: JsonSchemaProp) => Boolean(p.enum) || p.type === "boolean" || p.type === "integer" || p.type === "number";
const trim = (x: number) => String(Number(x.toPrecision(4)));

/** One row per searchable parameter, none included, numeric ranges seeded around the default inside schema bounds. */
export function defaultRanges(props: Record<string, JsonSchemaProp>): RangeRows {
  const rows: RangeRows = {};
  for (const [name, p] of Object.entries(props)) {
    if (!searchable(p)) continue;
    if (p.enum) { rows[name] = { include: false, min: "", max: "", step: "", values: [...p.enum] }; continue; }
    if (p.type === "boolean") { rows[name] = { include: false, min: "", max: "", step: "", values: [false, true] }; continue; }
    const isInt = p.type === "integer";
    const d = typeof p.default === "number" ? p.default : 1;
    let lo = d > 0 ? d / 2 : 0;
    let hi = d > 0 ? d * 2 : 10;
    let step = d > 0 ? d / 5 : 1;
    const floor = p.minimum ?? p.exclusiveMinimum;
    if (floor !== undefined) lo = Math.max(lo, floor);
    if (p.maximum !== undefined) hi = Math.min(hi, p.maximum);
    if (isInt) { lo = Math.ceil(lo); hi = Math.floor(hi); step = Math.max(1, Math.round(step)); }
    if (hi <= lo) hi = lo + (isInt ? step : step || 1);
    rows[name] = { include: false, min: trim(lo), max: trim(hi), step: trim(step) };
  }
  return rows;
}

const count = (r: RangeRow) =>
  r.values ? r.values.length : Math.floor((Number(r.max) - Number(r.min)) / Number(r.step) + 1e-9) + 1;

/** Number of combinations the included ranges describe (what the grid would be before sampling). */
export function gridSize(rows: RangeRows, _props: Record<string, JsonSchemaProp>): number {
  let n = 1;
  let any = false;
  for (const r of Object.values(rows)) {
    if (!r.include) continue;
    any = true;
    const c = count(r);
    n *= Number.isFinite(c) && c > 0 ? c : 0;
  }
  return any ? n : 0;
}

/** Same rules as the server's param_values(); null when valid. */
export function rangesError(rows: RangeRows, props: Record<string, JsonSchemaProp>): string | null {
  const included = Object.entries(rows).filter(([, r]) => r.include);
  if (included.length === 0) return "Select at least one parameter to search";
  for (const [name, r] of included) {
    if (r.values) { if (r.values.length === 0) return `${name}: no values`; continue; }
    const [lo, hi, st] = [r.min, r.max, r.step].map((s) => (s.trim() === "" ? NaN : Number(s)));
    if (![lo, hi, st].every(Number.isFinite)) return `${name}: min, max and step must be numbers`;
    if (!(st > 0)) return `${name}: step must be > 0`;
    if (hi < lo) return `${name}: max must be ≥ min`;
    if (props[name]?.type === "integer" && ![lo, hi, st].every(Number.isInteger)) return `${name}: integer parameter needs a whole-number range`;
  }
  return null;
}

export function toRangesPayload(rows: RangeRows, _props: Record<string, JsonSchemaProp>): Record<string, RangeSpec> {
  const out: Record<string, RangeSpec> = {};
  for (const [name, r] of Object.entries(rows)) {
    if (!r.include) continue;
    out[name] = r.values ? { values: r.values } : { min: Number(r.min), max: Number(r.max), step: Number(r.step) };
  }
  return out;
}

export interface Significance { deflated_sharpe: number; pbo: number | null; plateau_score: number | null }

/** Plain-language read of the overfitting statistics for the winner. */
export function verdict(o: Significance | null | undefined): { level: "good" | "warn" | "bad"; text: string } {
  if (!o) return { level: "warn", text: "Not enough trials or bars for significance statistics — treat the winner as unproven." };
  const reasons: string[] = [];
  const dsr = o.deflated_sharpe;
  const bad = dsr < 0.5 || ((o.pbo ?? 0) > 0.5 && dsr < 0.95);
  if (dsr < 0.5) reasons.push(`Deflated Sharpe ${dsr.toFixed(2)} — after accounting for the number of trials the edge is not distinguishable from luck`);
  else if (dsr < 0.95) reasons.push(`Deflated Sharpe ${dsr.toFixed(2)} — below the 0.95 bar`);
  if (o.pbo !== null && o.pbo > 0.3) reasons.push(`PBO ${(o.pbo * 100).toFixed(0)}% — the in-sample winner often loses out-of-sample`);
  if (o.plateau_score !== null && o.plateau_score < 0.5) reasons.push(`plateau ${o.plateau_score.toFixed(2)} — the winner is a spike, neighbouring parameters do much worse`);
  const good = dsr >= 0.95 && (o.pbo === null || o.pbo <= 0.3) && (o.plateau_score === null || o.plateau_score >= 0.5);
  if (good) return { level: "good", text: `Deflated Sharpe ${dsr.toFixed(2)}, low overfitting probability — passes the screen (still confirm out-of-sample and in paper).` };
  return { level: bad ? "bad" : "warn", text: reasons.join("; ") + "." };
}
