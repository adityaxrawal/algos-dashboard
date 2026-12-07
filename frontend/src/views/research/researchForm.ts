import type { JsonSchemaProp } from "../../api/v1";
import type { RangeRow, RangeRows, RangeSpec } from "./researchTypes";

const searchable = (p: JsonSchemaProp) => Boolean(p.enum) || p.type === "boolean" || p.type === "integer" || p.type === "number";
const trim = (x: number) => String(Number(x.toPrecision(4)));

function clampRange(lo: number, hi: number, p: JsonSchemaProp): { lo: number; hi: number } {
  const floor = p.minimum ?? p.exclusiveMinimum;
  const clampedLo = floor !== undefined ? Math.max(lo, floor) : lo;
  const clampedHi = p.maximum !== undefined ? Math.min(hi, p.maximum) : hi;
  return { lo: clampedLo, hi: clampedHi };
}

function snapRange(lo: number, hi: number, step: number, isInt: boolean): { lo: number; hi: number; step: number } {
  if (!isInt) return { lo, hi: hi <= lo ? lo + (step || 1) : hi, step };
  const s = Math.max(1, Math.round(step));
  const intLo = Math.ceil(lo);
  const intHi = Math.floor(hi);
  return { lo: intLo, hi: intHi <= intLo ? intLo + s : intHi, step: s };
}

function defaultNumericRow(p: JsonSchemaProp): RangeRow {
  const d = typeof p.default === "number" ? p.default : 1;
  const rawLo = d > 0 ? d / 2 : 0;
  const rawHi = d > 0 ? d * 2 : 10;
  const rawStep = d > 0 ? d / 5 : 1;
  const clamped = clampRange(rawLo, rawHi, p);
  const snapped = snapRange(clamped.lo, clamped.hi, rawStep, p.type === "integer");
  return { include: false, min: trim(snapped.lo), max: trim(snapped.hi), step: trim(snapped.step) };
}

function defaultRowForProp(p: JsonSchemaProp): RangeRow | null {
  if (!searchable(p)) return null;
  if (p.enum) return { include: false, min: "", max: "", step: "", values: [...p.enum] };
  if (p.type === "boolean") return { include: false, min: "", max: "", step: "", values: [false, true] };
  return defaultNumericRow(p);
}

/** One row per searchable parameter, none included, numeric ranges seeded around the default inside schema bounds. */
export function defaultRanges(props: Record<string, JsonSchemaProp>): RangeRows {
  const rows: RangeRows = {};
  for (const [name, p] of Object.entries(props)) {
    const row = defaultRowForProp(p);
    if (row) rows[name] = row;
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

function validateRangeRow(name: string, r: RangeRow, prop?: JsonSchemaProp): string | null {
  if (r.values) return r.values.length === 0 ? `${name}: no values` : null;
  const [lo, hi, st] = [r.min, r.max, r.step].map((s) => (s.trim() === "" ? NaN : Number(s)));
  if (![lo, hi, st].every(Number.isFinite)) return `${name}: min, max and step must be numbers`;
  if (!(st > 0)) return `${name}: step must be > 0`;
  if (hi < lo) return `${name}: max must be ≥ min`;
  if (prop?.type === "integer" && ![lo, hi, st].every(Number.isInteger)) return `${name}: integer parameter needs a whole-number range`;
  return null;
}

/** Same rules as the server's param_values(); null when valid. */
export function rangesError(rows: RangeRows, props: Record<string, JsonSchemaProp>): string | null {
  const included = Object.entries(rows).filter(([, r]) => r.include);
  if (included.length === 0) return "Select at least one parameter to search";
  for (const [name, r] of included) {
    const err = validateRangeRow(name, r, props[name]);
    if (err) return err;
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
