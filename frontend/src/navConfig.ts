import type { WorkspaceId } from "./types/terminal";

/**
 * Navigation model: four modes (what the trader is doing), each with numbered screens.
 * `WorkspaceId` stays the single source of truth for what is rendered, so F-keys, ⌘K and deep links are unchanged.
 */
export type ModeId = "MONITOR" | "BUILD" | "DATA" | "SYSTEM";

export interface Mode {
  id: ModeId;
  label: string;
  /** Digit hotkey order = array order. */
  screens: WorkspaceId[];
}

export const MODES: Mode[] = [
  { id: "MONITOR", label: "MONITOR", screens: ["MONITOR", "F1_FLEET", "F5_BLOTTER", "F11_ACCOUNT", "F9_BROKER"] },
  { id: "BUILD", label: "BUILD", screens: ["F2_STRATEGY", "F4_BACKTEST", "F12_RESEARCH", "F13_LIBRARY"] },
  { id: "DATA", label: "DATA", screens: ["F3_INSTRUMENTS", "F6_DATA"] },
  { id: "SYSTEM", label: "SYSTEM", screens: ["F7_LOGS", "F10_SYSTEM", "F8_SETTINGS"] },
];

/** Tab labels inside a mode (shorter than the palette descriptions). */
export const SCREEN_LABEL: Record<WorkspaceId, string> = {
  MONITOR: "COCKPIT",
  F1_FLEET: "FLEET",
  F5_BLOTTER: "BLOTTER & RISK",
  F11_ACCOUNT: "ACCOUNT",
  F9_BROKER: "BROKER",
  F2_STRATEGY: "STRATEGIES",
  F4_BACKTEST: "BACKTEST LAB",
  F12_RESEARCH: "RESEARCH",
  F13_LIBRARY: "LIBRARY",
  F3_INSTRUMENTS: "INSTRUMENTS",
  F6_DATA: "MARKET DATA",
  F7_LOGS: "LOGS & ALERTS",
  F10_SYSTEM: "SYSTEM HEALTH",
  F8_SETTINGS: "SETTINGS",
};
