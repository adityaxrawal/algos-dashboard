import { describe, expect, it } from "vitest";
import type { CommandArg, CommandContext, DataCommand } from "../../api/v1";
import { argvPreview, canRun, initialValues, isRisky, missingRequired, precheckHint, recipeStepPreview, toFields } from "../commandForm";

const arg = (a: Partial<CommandArg> & { name: string }): CommandArg => ({
  flag: `--${a.name.replace(/_$/, "").replace(/_/g, "-")}`, kind: "str", help: "", choices: null, default: null,
  required: false, multiple: false, positional: false, min: null, max: null, ...a,
});

const cmd = (c: Partial<DataCommand> & { name: string; args: CommandArg[] }): DataCommand => ({
  help: "", group: "NSE & universes", source: "NSE", duration: "", automated: "", needs_token: false, lock: null,
  read_only: false, market_hours: false, market_hours_when: null, risk: "safe", risk_when: null, dry_run: false,
  last_run: null, active_job: null, ...c,
});

const nseFetch = cmd({ name: "nse-fetch", args: [
  arg({ name: "datasets", flag: null, positional: true, multiple: true, required: true, kind: "choice", choices: ["bhavcopy", "fo_ban"] }),
  arg({ name: "from_", flag: "--from", kind: "date" }),
  arg({ name: "days", kind: "int" }),
  arg({ name: "since_last_ok", kind: "bool" }),
] });
const extract = cmd({ name: "constituents-extract", args: [
  arg({ name: "index", flag: null, positional: true, required: true }),
  arg({ name: "names", multiple: true, required: true }),
] });
const layout = cmd({ name: "nse-layout", risk: "confirm", risk_when: { action: ["migrate", "finalize", "compact"] }, args: [
  arg({ name: "action", flag: null, positional: true, required: true, kind: "choice", choices: ["status", "migrate"] }),
] });
const ctx: CommandContext = { market_open: true, nightly_running: false, bulk_lock_holder: null, token: { configured: true, valid: true }, active: {} };

describe("schema -> form -> fields (M33.6)", () => {
  it("starts empty, or from a prefill", () => {
    expect(initialValues(nseFetch)).toEqual({ datasets: [], from_: "", days: "", since_last_ok: false });
    expect(initialValues(nseFetch, { datasets: ["fo_ban"], since_last_ok: true }).datasets).toEqual(["fo_ban"]);
    expect(initialValues(extract, { names: ["Nifty 500", "CNX 500"] }).names).toBe("Nifty 500\nCNX 500");
  });
  it("leaves empty inputs out, numbers as numbers, one list item per line", () => {
    const v = { ...initialValues(nseFetch), datasets: ["bhavcopy"], days: " 7 ", since_last_ok: true };
    expect(toFields(nseFetch, v)).toEqual({ datasets: ["bhavcopy"], days: 7, since_last_ok: true });
    expect(toFields(extract, { index: "nifty500", names: "Nifty 500\n\n CNX 500 " })).toEqual({ index: "nifty500", names: ["Nifty 500", "CNX 500"] });
    expect(toFields(nseFetch, { ...initialValues(nseFetch), days: "7x" }).days).toBe("7x"); // the server refuses it
  });
  it("lists required inputs that are empty", () => {
    expect(missingRequired(nseFetch, {})).toEqual(["datasets"]);
    expect(missingRequired(nseFetch, { datasets: ["bhavcopy"] })).toEqual([]);
  });
});

describe("argv preview", () => {
  it("positionals first, then options, in schema order; quoted for reading", () => {
    expect(argvPreview(nseFetch, { since_last_ok: true, datasets: ["bhavcopy", "fo_ban"], days: 7 }))
      .toBe("algod nse-fetch bhavcopy fo_ban --days 7 --since-last-ok");
    expect(argvPreview(extract, { index: "nifty500", names: ["Nifty 500", "S&P CNX 500"] }))
      .toBe("algod constituents-extract nifty500 --names 'Nifty 500' 'S&P CNX 500'");
  });
});

describe("recipe step preview", () => {
  it("is the real command line: positionals bare, {today} left for the run to fill in", () => {
    expect(recipeStepPreview(nseFetch, { command: "nse-fetch", fields: { datasets: ["fo_ban"], from_: "2008-01-01" }, when_file: null }))
      .toBe("algod nse-fetch fo_ban --from 2008-01-01");
    expect(recipeStepPreview(extract, { command: "constituents-extract", fields: { index: "nifty50", names: ["Nifty 50"] }, when_file: "x.csv" }))
      .toBe("algod constituents-extract nifty50 --names 'Nifty 50'   (only if x.csv exists)");
    expect(recipeStepPreview(nseFetch, { command: "nse-fetch", fields: { datasets: ["bhavcopy"], from_: "{today}" }, when_file: null }))
      .toBe("algod nse-fetch bhavcopy --from {today}");
  });
  it("falls back to the step's fields when the command is not in the list", () => {
    expect(recipeStepPreview(undefined, { command: "x", fields: { once: true, cap: 5 }, when_file: null })).toBe("algod x --once --cap 5");
  });
});

describe("typed-confirm gate", () => {
  it("only risky actions need the typed name", () => {
    expect(isRisky(layout, { action: "status" })).toBe(false);
    expect(isRisky(layout, { action: "migrate" })).toBe(true);
    expect(canRun(layout, { action: "status" }, "")).toBe(true);
    expect(canRun(layout, { action: "migrate" }, "")).toBe(false);
    expect(canRun(layout, { action: "migrate" }, "nse-layout ")).toBe(true);
    expect(canRun(nseFetch, {}, "")).toBe(false); // required input empty
  });
});

describe("pre-check hints mirror the server", () => {
  const bulk = cmd({ name: "bars-backfill", lock: "bulk", needs_token: true, dry_run: true, args: [] });
  const spreads = cmd({ name: "option-spreads", market_hours: true, args: [arg({ name: "force", kind: "bool" })] });
  it("names the reason", () => {
    expect(precheckHint(bulk, {}, ctx)).toBeNull();
    expect(precheckHint(bulk, {}, { ...ctx, bulk_lock_holder: "fetch-history daily (pid 9)" })).toContain("fetch-history daily");
    expect(precheckHint(bulk, { dry_run: true }, { ...ctx, bulk_lock_holder: "x" })).toBeNull();
    expect(precheckHint(bulk, {}, { ...ctx, nightly_running: true })).toContain("nightly");
    expect(precheckHint(cmd({ name: "data-status", read_only: true, args: [] }), {}, { ...ctx, nightly_running: true })).toBeNull();
    expect(precheckHint(bulk, {}, { ...ctx, token: { configured: true, valid: false } })).toContain("expired");
    expect(precheckHint(spreads, {}, { ...ctx, market_open: false })).toContain("closed");
    expect(precheckHint(spreads, { force: true }, { ...ctx, market_open: false })).toBeNull();
    expect(precheckHint(bulk, {}, { ...ctx, active: { "bars-backfill": "j1" } })).toContain("already running");
  });
});
