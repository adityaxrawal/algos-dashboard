import { describe, expect, it } from "vitest";
import type { GateEstimate, GateRunSummary, LibraryLine, LibraryRow } from "../../../api/v1";
import {
  batchEta,
  checkCell,
  coverageText,
  gridSlices,
  holdoutAction,
  paperAction,
  selectable,
  sortRows,
  stateBadge,
  verdictText,
} from "../libraryTable";

const line = (over: Partial<LibraryLine> = {}): LibraryLine => ({
  key: "",
  label: "NIFTY",
  gated: false,
  run: null,
  coverage: { kind: "option_legs", pct: 97.5, report: "r.json", note: "" },
  ...over,
});

const row = (over: Partial<LibraryRow> = {}): LibraryRow => ({
  strategy_id: "s",
  name: "s",
  version: "1.0.0",
  summary: "",
  plugin_missing: false,
  prereg: { id: "p", holdout_start: "2025-12-01", sleeve: "fno", grid_points: 4, hash: "h", version_matches: true, error: null },
  trials: 0,
  gate: { status: "open", latest: null },
  promotion: { passed: false, sessions: 0, required_sessions: 20 },
  stage: "registered",
  instrument: "index options",
  lines: [line()],
  ...over,
});

describe("library table order", () => {
  it("sorts by funnel stage, then name — never by Sharpe", () => {
    const rows = [
      row({ strategy_id: "z-reg", name: "z-reg" }),
      row({ strategy_id: "a-draft", name: "a-draft", stage: "draft", prereg: null }),
      row({ strategy_id: "b-fail", name: "b-fail", stage: "gate failed" }),
      row({ strategy_id: "a-reg", name: "a-reg" }),
      row({ strategy_id: "m-pass", name: "m-pass", stage: "gate passed" }),
      row({ strategy_id: "q-promo", name: "q-promo", stage: "promotable" }),
      row({ strategy_id: "x-gone", name: "x-gone", stage: "plugin missing", plugin_missing: true }),
    ];
    expect(sortRows(rows).map((r) => r.strategy_id)).toEqual(["q-promo", "m-pass", "a-reg", "z-reg", "b-fail", "a-draft", "x-gone"]);
  });
});

describe("state badge", () => {
  it("names each funnel state", () => {
    expect(stateBadge(row({ stage: "draft", prereg: null })).text).toBe("DRAFT");
    expect(stateBadge(row()).text).toBe("APPROVED");
    expect(stateBadge(row({ stage: "gate failed" })).text).toBe("GATED");
    expect(stateBadge(row({ stage: "hold-out spent" })).text).toBe("HOLD-OUT");
    expect(stateBadge(row({ stage: "plugin missing", plugin_missing: true })).text).toBe("PLUGIN MISSING");
    expect(stateBadge(row({ stage: "promotable", promotion: { passed: true, sessions: 20, required_sessions: 20 } })).text).toBe("PROMOTABLE");
  });
  it("a passed gate with paper sessions shows paper n/N", () => {
    const b = stateBadge(row({ stage: "gate passed", promotion: { passed: false, sessions: 7, required_sessions: 20 } }));
    expect(b.text).toBe("PAPER 7/20");
    expect(stateBadge(row({ stage: "gate passed" })).text).toBe("GATED");
  });
});

describe("selectable", () => {
  it("only an approved prereg with an ungated line can be selected", () => {
    expect(selectable(row()).ok).toBe(true);
    expect(selectable(row({ stage: "draft", prereg: null })).why).toMatch(/no approved prereg/);
    expect(selectable(row({ plugin_missing: true, stage: "plugin missing" })).why).toMatch(/plugin/);
    expect(selectable(row({ lines: [line({ gated: true })] })).why).toMatch(/already gated/);
    const broken = row({ prereg: { ...row().prereg!, error: "folds: bad" } });
    expect(selectable(broken).why).toMatch(/folds: bad/);
    const drift = row({ prereg: { ...row().prereg!, version_matches: false } });
    expect(selectable(drift).why).toMatch(/version/);
    expect(selectable(row({ lines: [line({ gated: true }), line({ key: "BANKNIFTY", label: "BANKNIFTY" })] })).ok).toBe(true);
  });
});

describe("cells", () => {
  const run = {
    run_id: 1, batch_id: 1, status: "done" as const, verdict: "FAIL", selected: { w: 2 }, trials: 9, finished_at: null,
    error: null, source: "api", imported: false,
    checks: {
      oos_sharpe: { value: 0.41234, passed: false, threshold: "≥ 0.8" },
      stress_replay: { value: "—", passed: null },
    },
  };
  it("verdict is NOT RUN without a run and the status while one is not done", () => {
    expect(verdictText(line())).toBe("NOT RUN");
    expect(verdictText(line({ run: { ...run, status: "running", verdict: null } }))).toBe("RUNNING");
    expect(verdictText(line({ run: { ...run, status: "refused", verdict: null } }))).toBe("REFUSED");
    expect(verdictText(line({ run }))).toBe("FAIL");
  });
  it("check cells carry the value, pass state and threshold", () => {
    expect(checkCell(line({ run }), "oos_sharpe")).toEqual({ text: "0.41", passed: false, title: "≥ 0.8" });
    expect(checkCell(line({ run }), "stress_replay")).toEqual({ text: "—", passed: null, title: "" });
    expect(checkCell(line({ run }), "pbo").text).toBe("—");
    expect(checkCell(line(), "oos_sharpe").text).toBe("—");
  });
  it("coverage reads as a percent of option legs or symbols with bars", () => {
    expect(coverageText(line().coverage)).toBe("97.5 %");
    expect(coverageText({ kind: "option_legs", pct: null, report: null, note: "no fno-coverage report for NIFTY" })).toBe("—");
    expect(coverageText({ kind: "symbols", have: 480, total: 500, note: "" })).toBe("480/500");
    expect(coverageText({ kind: "signal", have: 1, total: 1, note: "" })).toBe("1/1");
    expect(coverageText({ kind: "unknown", pct: null, note: "the prereg has no loadable gate-spec" })).toBe("—");
  });
});

describe("batch ETA", () => {
  const est = (strategy_id: string, underlying: string, s: number | null): GateEstimate => ({
    strategy_id, prereg: "p", underlying, grid_points: 1, engine_runs: 1, full_window_runs: 1, est_seconds: s, data_gap: null,
  });
  const r = (strategy_id: string, underlying: string, status: GateRunSummary["status"], started_at: string | null = null): GateRunSummary => ({
    id: 1, strategy_id, prereg: "p", underlying, status, verdict: null, started_at, finished_at: null, error: null, report_path: null,
  });
  it("adds queued estimates and what is left of the running one", () => {
    const now = Date.parse("2026-12-09T10:01:00Z");
    const runs = [r("a", "", "done"), r("b", "NIFTY", "running", "2026-12-09T10:00:00Z"), r("b", "BANKNIFTY", "queued")];
    expect(batchEta(runs, [est("a", "", 30), est("b", "NIFTY", 100), est("b", "BANKNIFTY", 50)], now)).toBe(90);
    expect(batchEta(runs, [est("a", "", 30), est("b", "NIFTY", 50), est("b", "BANKNIFTY", 50)], now)).toBe(50);
  });
  it("is unknown while any open run has no timing yet", () => {
    expect(batchEta([r("a", "", "queued")], [est("a", "", null)], 0)).toBeNull();
    expect(batchEta([r("a", "", "queued")], [], 0)).toBeNull();
  });
});

describe("grid heatmap", () => {
  it("lays two parameters out as rows x columns", () => {
    const grid = [
      { params: { a: 1, b: 10 }, sharpe: 0.1 }, { params: { a: 1, b: 20 }, sharpe: 0.2 },
      { params: { a: 2, b: 10 }, sharpe: 0.3 }, { params: { a: 2, b: 20 }, sharpe: 0.4 },
    ];
    const [s] = gridSlices(grid, { a: 2, b: 20 });
    expect(s.yKey).toBe("a");
    expect(s.xKey).toBe("b");
    expect(s.ys).toEqual([1, 2]);
    expect(s.xs).toEqual([10, 20]);
    expect(s.cells).toEqual([[0.1, 0.2], [0.3, 0.4]]);
    expect(s.selected).toEqual([1, 1]);
  });
  it("one parameter is a single row; a third makes one slice per value", () => {
    expect(gridSlices([{ params: { a: 1 }, sharpe: 1 }, { params: { a: 2 }, sharpe: 2 }], null)[0].cells).toEqual([[1, 2]]);
    const three = [1, 2].flatMap((c) => [1, 2].flatMap((a) => [5, 6].map((b) => ({ params: { a, b, c }, sharpe: a + b + c }))));
    const slices = gridSlices(three, null);
    expect(slices.map((s) => s.title)).toEqual(["c = 1", "c = 2"]);
    expect(slices[1].cells).toEqual([[8, 9], [9, 10]]);
  });
});

describe("hold-out action (M30.4 / M31.2)", () => {
  const run = {
    run_id: 7, batch_id: 3, status: "done" as const, verdict: "PASS", checks: null, selected: null, trials: null,
    finished_at: null, error: null, source: "holdout", imported: false,
  };
  it("offers the one run only when the line passed §6.2 and has not run it", () => {
    expect(holdoutAction(line({ holdout: null, holdout_ready: { ok: true, why: "" } })).kind).toBe("run");
    const no = holdoutAction(line({ holdout: null, holdout_ready: { ok: false, why: "no §6.2 pass yet" } }));
    expect(no.kind).toBe("none");
    expect(no.why).toBe("no §6.2 pass yet");
    expect(holdoutAction(line()).kind).toBe("none"); // an older server without the field: never offered
  });
  it("a taken run is opened, never offered again", () => {
    const a = holdoutAction(line({ holdout: run, holdout_ready: { ok: false, why: "already had its hold-out run (pass)" } }));
    expect(a.kind).toBe("open");
    expect(a.text).toBe("PASS");
    expect(holdoutAction(line({ holdout: { ...run, status: "running", verdict: null }, holdout_ready: { ok: true, why: "" } })).text).toBe("RUNNING");
  });
});

describe("paper action (M30.4 / M31.3)", () => {
  it("creates only after the hold-out passed, then opens the deployment it made", () => {
    expect(paperAction(line({ paper: { ok: true, why: "", deployment_id: null } })).kind).toBe("create");
    const wait = paperAction(line({ paper: { ok: false, why: "paper comes after its one §6.3 hold-out run passes", deployment_id: null } }));
    expect(wait.kind).toBe("none");
    expect(wait.why).toMatch(/hold-out/);
    const open = paperAction(line({ paper: { ok: false, why: "already has paper deployment dep-1", deployment_id: "dep-1" } }));
    expect(open).toMatchObject({ kind: "open", text: "dep-1" });
    expect(paperAction(line()).kind).toBe("none");
  });
});
