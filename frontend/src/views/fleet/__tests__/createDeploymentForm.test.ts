import { describe, expect, it } from "vitest";
import type { InstrumentV1 } from "../../../api/v1";
import { DEFAULT_FNO } from "../../fnoTypes";
import { DEFAULT_SIZING } from "../../sizingTypes";
import { buildDeploymentBody, deploymentFormError, timeframeChoice } from "../createDeploymentForm";

const sampleInst = {
  instrument_id: "NSE_EQ:RELIANCE",
  symbol: "RELIANCE",
  segment: "NSE_EQ",
  instrument_type: "EQUITY",
  security_id: "2885",
  name: "Reliance",
  lot_size: 1,
  expiry: null,
  kind: "equity",
} as unknown as InstrumentV1;

describe("createDeploymentForm", () => {
  it("validates required strategy, instruments/universe, and positive capital", () => {
    expect(deploymentFormError({
      strategyId: "", picked: [], universeName: "", capital: "100000", sizing: DEFAULT_SIZING, fno: DEFAULT_FNO,
    })).toBe("Select a strategy");

    expect(deploymentFormError({
      strategyId: "ema", picked: [], universeName: "", capital: "100000", sizing: DEFAULT_SIZING, fno: DEFAULT_FNO,
    })).toBe("Pick at least one instrument (or select a universe)");

    expect(deploymentFormError({
      strategyId: "ema", picked: [sampleInst], universeName: "", capital: "0", sizing: DEFAULT_SIZING, fno: DEFAULT_FNO,
    })).toBe("Capital must be > 0");

    expect(deploymentFormError({
      strategyId: "ema", picked: [], universeName: "NIFTY50", capital: "100000", sizing: DEFAULT_SIZING, fno: DEFAULT_FNO,
    })).toBeNull();
  });

  it("builds deployment payload with numeric risk and optional session/source fields", () => {
    const body = buildDeploymentBody({
      strategyId: "ema",
      mode: "paper",
      params: { fast: 9 },
      picked: [sampleInst],
      universeName: "",
      capital: "250000",
      risk: { max_daily_loss: "5000", max_open_positions: "" },
      sizing: DEFAULT_SIZING,
      fno: DEFAULT_FNO,
      allowOvernight: true,
      session: { entry_start: "09:20", entry_end: "" },
      sourceRunId: "bt_123",
      timeframe: "15m",
    });

    expect(body).toMatchObject({
      strategy_id: "ema",
      mode: "paper",
      params: { fast: 9 },
      instrument_ids: ["NSE_EQ:RELIANCE"],
      capital: "250000",
      risk: { max_daily_loss: 5000 },
      allow_overnight: true,
      session: { entry_start: "09:20" },
      source_run_id: "bt_123",
      timeframe: "15m",
    });
    expect(body).not.toHaveProperty("config_hash"); // M31.3: the server looks the hash up from the run, never trusts one sent
  });

  it("offers the plugin's timeframes, defaulting to its only one, else 5m (M31.3)", () => {
    expect(timeframeChoice(["daily"], "")).toEqual({ options: ["daily"], value: "daily" });
    expect(timeframeChoice(["1m", "5m", "daily"], "")).toEqual({ options: ["1m", "5m", "daily"], value: "5m" });
    expect(timeframeChoice(["1m", "5m", "daily"], "daily").value).toBe("daily");
    expect(timeframeChoice(["5m"], "daily").value).toBe("5m"); // a choice left from another strategy is dropped
    expect(timeframeChoice([], "").options).toContain("daily"); // a plugin that states none accepts any
    expect(timeframeChoice(undefined, "").value).toBe("5m");
  });
});
