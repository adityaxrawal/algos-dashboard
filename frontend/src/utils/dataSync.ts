import type { LiveBar, SyncStatus } from "../api/v1";
import type { BarPoint } from "../types/terminal";
import { fmtIstTime } from "./istTime";

export type ChipTone = "pos" | "cyan" | "amber" | "neg" | "muted";

const RANK: Record<ChipTone, number> = { muted: 0, pos: 1, cyan: 2, amber: 3, neg: 4 };
const n = (x: number) => x.toLocaleString("en-IN");

function syncPart(s: SyncStatus): { tone: ChipTone; text: string; title: string } {
  const { done_today, total } = s.progress;
  switch (s.state) {
    case "syncing":
      return { tone: "cyan", text: `SYNC ${n(done_today)}/${n(total)}`, title: `Syncing: ${n(done_today)} of ${n(total)} tasks done today` };
    case "current":
      return { tone: "pos", text: "SYNC CURRENT", title: `Every series is up to date${s.last_eod_date ? ` (last EOD ${s.last_eod_date})` : ""}` };
    case "waiting_token":
      return { tone: "neg", text: "SYNC WAITING TOKEN", title: "The Dhan token was refused: renew it in F9 BROKER and the sync resumes by itself" };
    case "budget_exhausted":
      return { tone: "amber", text: `SYNC BUDGET USED ${n(done_today)}/${n(total)}`, title: `Today's sync allotment (${n(s.budget.allotment)} requests) is used; the rest continues tomorrow` };
    case "cooldown":
      return { tone: "amber", text: "SYNC COOLDOWN", title: `Dhan asked us to back off until ${fmtIstTime(s.cooldown_until)} IST${s.cooldown_reason ? `: ${s.cooldown_reason}` : ""}` };
    case "error":
      return { tone: "neg", text: `SYNC ${n(s.tasks.failed)} FAILED`, title: "Some sync tasks failed: open F6 DATA to see the errors and retry" };
    case "paused":
      return { tone: "amber", text: "SYNC PAUSED", title: "The background sync is paused (F6 DATA → Resume)" };
    default:
      return { tone: "muted", text: "SYNC OFF", title: "Background sync is off (Settings → data_sync.enabled)" };
  }
}

function livePart(s: SyncStatus): { tone: ChipTone; text: string; title: string } | null {
  const l = s.live;
  if (!l?.running) return null;
  const last = l.last_bar ? fmtIstTime(l.last_bar).slice(0, 5) : "—";
  if (!l.connected)
    return { tone: l.feed === "waiting_token" ? "neg" : "amber", text: `LIVE DOWN · ${last}`, title: `Live feed ${l.feed ?? "not connected"}; last bar ${last} IST` };
  return {
    tone: "pos",
    text: `LIVE ${n(l.seen ?? 0)}/${n(l.instruments ?? 0)} · ${last}`,
    title: `Live capture: ${l.seen ?? 0} of ${l.instruments ?? 0} instruments have ticked today; last bar ${last} IST`,
  };
}

/** The top-bar chip, e.g. `SYNC 1,204/3,812 · LIVE 509/510 · 10:42`; the tone is the worse of the two parts. */
export function syncChip(s: SyncStatus | undefined): { tone: ChipTone; text: string; title: string; state: string } {
  if (!s) return { tone: "muted", text: "SYNC —", title: "Data sync status unavailable", state: "unknown" };
  const parts = [syncPart(s), livePart(s)].filter((p): p is NonNullable<typeof p> => p !== null);
  const tone = parts.reduce<ChipTone>((t, p) => (RANK[p.tone] > RANK[t] ? p.tone : t), "muted");
  return { tone, text: parts.map((p) => p.text).join(" · "), title: parts.map((p) => p.title).join("\n"), state: s.state };
}

/** Official bars plus today's live bars for minutes the official store does not have yet, flagged provisional. */
export function mergeLiveBars(official: BarPoint[], live: LiveBar[] | undefined): BarPoint[] {
  if (!live?.length) return official;
  const have = new Set(official.map((b) => new Date(b.time).getTime()));
  const extra = live
    .filter((b) => b.provisional && !have.has(new Date(b.time).getTime()))
    .map((b) => ({ time: b.time, open: b.open, high: b.high, low: b.low, close: b.close, volume: b.volume, provisional: true }));
  return extra.length ? [...official, ...extra].sort((a, b) => new Date(a.time).getTime() - new Date(b.time).getTime()) : official;
}

/** The red banner (M32.17): sync or live capture stopped because Dhan refused the token. */
export function tokenBlocked(s: SyncStatus | undefined): { sync: boolean; live: boolean } | null {
  if (!s) return null;
  const sync = s.state === "waiting_token";
  const live = Boolean(s.live?.running && s.live.feed === "waiting_token");
  return sync || live ? { sync, live } : null;
}
