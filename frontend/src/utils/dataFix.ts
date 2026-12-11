import type { DatasetHealth } from "../api/v1";
import { istDateDaysAgo } from "./istTime";

/** M33.7: the command that brings a red / amber dataset current, opened in COMMANDS with these fields (the person
 *  still reviews and presses RUN). null = nothing to run (fixed by hand, e.g. the holiday calendar). */
export interface FixAction { command: string; fields: Record<string, unknown> }

const NSE_DATASETS = new Set(["bhavcopy", "delivery_mto", "index_close", "participant_oi", "fo_ban", "fo_bhavcopy"]);

export function fixFor(d: Pick<DatasetHealth, "id">, nowMs: number = Date.now()): FixAction | null {
  const id = d.id;
  if (NSE_DATASETS.has(id)) return { command: "nse-fetch", fields: { datasets: [id], since_last_ok: true } };
  if (id === "dhan_daily") return { command: "data-sync", fields: { once: true, timeframes: "daily" } };
  if (id === "dhan_5m") return { command: "data-sync", fields: { once: true, timeframes: "5m" } };
  if (id === "press_releases") {
    return { command: "constituents-scan", fields: { from_: istDateDaysAgo(30, nowMs), to: istDateDaysAgo(0, nowMs) } };
  }
  if (id === "fno_options") return { command: "fno-backfill", fields: { underlying: "NIFTY", dry_run: true } };
  if (id === "margins") return { command: "margins-import", fields: {} };
  if (id === "fno_margin_sample") return { command: "margin-sample", fields: {} };
  if (id === "data_backup") return { command: "backup", fields: { data: true } };
  if (id === "reconciliation") return { command: "data-reconcile", fields: {} };
  if (id.startsWith("universe_")) {
    // `universe_nifty500-pit` -> constituents-build nifty500 (its start date is in the nightly settings: fill it in)
    return { command: "constituents-build", fields: { index: id.slice("universe_".length).replace(/-pit$/, "") } };
  }
  return null;
}

/** FIX is offered for a dataset that is red or amber and has a command that refreshes it. */
export function showFix(d: Pick<DatasetHealth, "id" | "status">): boolean {
  return (d.status === "red" || d.status === "amber") && fixFor(d) !== null;
}
