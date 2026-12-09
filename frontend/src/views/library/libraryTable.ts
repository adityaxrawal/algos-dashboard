import type { GateEstimate, GateGridPoint, GateRunSummary, LibraryCoverage, LibraryLine, LibraryRow } from "../../api/v1";

/**
 * M30.1 library table logic (pure, unit-tested): funnel order, state badges, which rows a batch may take, and the
 * per-underlying cells. The table is never sorted by a performance number (requirements §6.2: no cherry-picking).
 */

/** React Query keys; every key starts with ["v1", "library"], which job frames invalidate. */
export const libraryKeys = {
  catalog: ["v1", "library", "catalog"] as const,
  batches: ["v1", "library", "batches"] as const,
  batch: (id: number) => ["v1", "library", "batch", id] as const,
  run: (id: number) => ["v1", "library", "run", id] as const,
  estimate: (ids: string[]) => ["v1", "library", "estimate", ...ids] as const,
};

/** Furthest along the funnel first; then the work that can be started; then what is stuck. */
export const STAGE_ORDER = ["promotable", "gate passed", "registered", "gate failed", "hold-out spent", "draft", "plugin missing"];

const stageRank = (s: string) => {
  const i = STAGE_ORDER.indexOf(s);
  return i < 0 ? STAGE_ORDER.length : i;
};

export function sortRows(rows: LibraryRow[]): LibraryRow[] {
  return [...rows].sort((a, b) => stageRank(a.stage) - stageRank(b.stage) || a.name.localeCompare(b.name));
}

export type Tone = "pos" | "neg" | "amber" | "muted" | "default";

export function stateBadge(r: LibraryRow): { text: string; tone: Tone } {
  const sessions = Number(r.promotion?.sessions ?? 0);
  const need = Number(r.promotion?.required_sessions ?? 0);
  switch (r.stage) {
    case "plugin missing":
      return { text: "PLUGIN MISSING", tone: "neg" };
    case "draft":
      return { text: "DRAFT", tone: "muted" };
    case "registered":
      return { text: "APPROVED", tone: "default" };
    case "gate failed":
      return { text: "GATED", tone: "neg" };
    case "gate passed":
      return sessions > 0 ? { text: `PAPER ${sessions}/${need}`, tone: "amber" } : { text: "GATED", tone: "pos" };
    case "promotable":
      return { text: "PROMOTABLE", tone: "pos" };
    case "hold-out spent":
      return { text: "HOLD-OUT", tone: "muted" };
    default:
      return { text: r.stage.toUpperCase(), tone: "default" };
  }
}

/** A batch takes a strategy only with an approved, loadable prereg of the plugin's version and an ungated line. */
export function selectable(r: LibraryRow): { ok: boolean; why: string } {
  if (r.plugin_missing) return { ok: false, why: "the strategy plugin is missing" };
  if (!r.prereg) return { ok: false, why: "no approved prereg in registry.json" };
  if (r.prereg.error) return { ok: false, why: `prereg does not load: ${r.prereg.error}` };
  if (r.prereg.version_matches === false) return { ok: false, why: "the prereg names another plugin version" };
  if (r.lines.length > 0 && r.lines.every((l) => l.gated)) {
    return { ok: false, why: "already gated: one gate run per prereg (a re-run needs a new prereg)" };
  }
  return { ok: true, why: "" };
}

/** M30.4/M31.2: the HOLD-OUT cell — open the run once taken; the RUN button only for a line that passed §6.2 and never ran it. */
export function holdoutAction(l: LibraryLine): { kind: "open" | "run" | "none"; text: string; why: string } {
  const h = l.holdout;
  if (h) return { kind: "open", text: h.status === "done" ? h.verdict ?? "—" : h.status.toUpperCase(), why: h.error ?? "" };
  if (l.holdout_ready?.ok) return { kind: "run", text: "RUN HOLD-OUT", why: "" };
  return { kind: "none", text: "—", why: l.holdout_ready?.why ?? "" };
}

/** M30.4/M31.3: the PAPER cell — open the line's paper deployment, or create it once the hold-out passed. */
export function paperAction(l: LibraryLine): { kind: "open" | "create" | "none"; text: string; why: string } {
  const p = l.paper;
  if (p?.deployment_id) return { kind: "open", text: p.deployment_id, why: p.why };
  if (p?.ok) return { kind: "create", text: "CREATE PAPER", why: "" };
  return { kind: "none", text: "—", why: p?.why ?? "" };
}

export function verdictText(l: LibraryLine): string {
  if (!l.run) return "NOT RUN";
  if (l.run.status !== "done") return l.run.status.toUpperCase();
  return l.run.verdict ?? "—";
}

export function verdictTone(text: string): Tone {
  if (text === "PASS") return "pos";
  if (text === "FAIL" || text === "FAILED" || text === "REFUSED") return "neg";
  if (text === "RUNNING" || text === "QUEUED" || text.startsWith("NOT TESTABLE")) return "amber";
  return "muted";
}

export function fmtValue(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") return Number.isFinite(v) ? (Number.isInteger(v) ? String(v) : v.toFixed(2)) : "—";
  return String(v);
}

export function checkCell(l: LibraryLine, key: string): { text: string; passed: boolean | null; title: string } {
  const c = l.run?.checks?.[key];
  if (!c) return { text: "—", passed: null, title: "" };
  return { text: fmtValue(c.value), passed: c.passed, title: c.threshold ?? "" };
}

/** Table columns after the verdict, in plan order (M30.1). `bets` is the equity count, `min_trades` the F&O one. */
export const CHECK_COLUMNS: { key: string | string[]; label: string }[] = [
  { key: "oos_sharpe", label: "OOS SHARPE" },
  { key: "deflated_sharpe", label: "DSR" },
  { key: "pbo", label: "PBO" },
  { key: "max_drawdown", label: "MAX DD %" },
  { key: "cost_2x", label: "2× COST %" },
  { key: ["min_trades", "bets"], label: "TRADES/BETS" },
  { key: "post_regime", label: "POST-OCT-24 %" },
  { key: "stress_replay", label: "STRESS" },
];

export function columnCell(l: LibraryLine, key: string | string[]) {
  const keys = Array.isArray(key) ? key : [key];
  const k = keys.find((x) => l.run?.checks?.[x]) ?? keys[0];
  return checkCell(l, k);
}

export function coverageText(c: LibraryCoverage): string {
  if (c.kind === "unknown") return "—";
  if (c.kind === "option_legs") return c.pct === null || c.pct === undefined ? "—" : `${c.pct.toFixed(1)} %`;
  return `${c.have ?? 0}/${c.total ?? 0}`;
}

/** Seconds left in a batch: queued runs' estimates + what remains of the running one; null while any is unknown. */
export function batchEta(runs: GateRunSummary[], estimates: GateEstimate[], nowMs: number): number | null {
  let left = 0;
  for (const r of runs) {
    if (r.status !== "queued" && r.status !== "running") continue;
    const e = estimates.find((x) => x.strategy_id === r.strategy_id && x.underlying === r.underlying)?.est_seconds;
    if (e === null || e === undefined) return null;
    if (r.status === "running" && r.started_at) left += Math.max(0, e - (nowMs - Date.parse(r.started_at)) / 1000);
    else left += e;
  }
  return Math.round(left);
}

export function fmtSeconds(s: number | null): string {
  if (s === null) return "unknown until the strategy has run once";
  if (s < 90) return `${s}s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}

type Scalar = string | number | boolean | null;

export interface GridSlice {
  title: string;
  yKey: string;
  xKey: string;
  ys: Scalar[];
  xs: Scalar[];
  cells: (number | null)[][];
  /** [row, column] of the selected parameters in this slice, or null. */
  selected: [number, number] | null;
}

const uniqSorted = (vals: Scalar[]): Scalar[] => {
  const u = [...new Map(vals.map((v) => [JSON.stringify(v), v])).values()];
  return u.every((v) => typeof v === "number")
    ? (u as number[]).sort((a, b) => a - b)
    : u.sort((a, b) => String(a).localeCompare(String(b)));
};

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** M30.3 heatmap: first parameter down, second across, one slice per combination of any further parameters. */
export function gridSlices(grid: GateGridPoint[], selected: Record<string, unknown> | null | undefined): GridSlice[] {
  if (grid.length === 0) return [];
  const keys = Object.keys(grid[0].params);
  const [yKey, xKey] = keys.length >= 2 ? [keys[0], keys[1]] : ["", keys[0] ?? ""];
  const rest = keys.slice(2);
  const val = (p: GateGridPoint, k: string) => (k ? (p.params[k] as Scalar) : null);
  const groups = new Map<string, GateGridPoint[]>();
  for (const p of grid) {
    const id = JSON.stringify(rest.map((k) => p.params[k]));
    groups.set(id, [...(groups.get(id) ?? []), p]);
  }
  return [...groups.entries()].map(([id, pts]) => {
    const restVals = JSON.parse(id) as Scalar[];
    const ys = yKey ? uniqSorted(pts.map((p) => val(p, yKey))) : [null];
    const xs = uniqSorted(pts.map((p) => val(p, xKey)));
    const cells = ys.map((y) => xs.map((x) => pts.find((p) => same(val(p, yKey), y) && same(val(p, xKey), x))?.sharpe ?? null));
    let sel: [number, number] | null = null;
    if (selected && rest.every((k, i) => same(selected[k], restVals[i]))) {
      const yi = yKey ? ys.findIndex((y) => same(y, selected[yKey])) : 0;
      const xi = xs.findIndex((x) => same(x, selected[xKey]));
      sel = yi >= 0 && xi >= 0 ? [yi, xi] : null;
    }
    return { title: rest.map((k, i) => `${k} = ${restVals[i]}`).join(", "), yKey, xKey, ys, xs, cells, selected: sel };
  });
}
