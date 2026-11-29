import type { WorkspaceId } from "./types/terminal";

/** Shared workspace list for navigation chrome and the mobile bottom tab bar. */
export const WORKSPACES: { id: WorkspaceId; fkey: string; label: string }[] = [
  { id: "F1_FLEET", fkey: "F1", label: "FLEET" },
  { id: "F2_STRATEGY", fkey: "F2", label: "STRATEGY" },
  { id: "F3_ORB", fkey: "F3", label: "ORB" },
  { id: "F4_BACKTEST", fkey: "F4", label: "BACKTEST" },
  { id: "F5_BLOTTER", fkey: "F5", label: "BLOTTER" },
  { id: "F6_DATA", fkey: "F6", label: "DATA" },
  { id: "F7_LOGS", fkey: "F7", label: "LOGS" },
  { id: "F8_SETTINGS", fkey: "F8", label: "SETTINGS" },
];
