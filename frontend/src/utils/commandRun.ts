import type { BadgeTone } from "../components/ui/Badge";

/** M33.6 run console / history display helpers. */
export const RUN_TONE: Record<string, BadgeTone> = {
  queued: "muted", running: "cyan", completed: "pos", failed: "neg", cancelled: "amber", interrupted: "amber",
};

export function runTone(state: string | null | undefined): BadgeTone {
  return RUN_TONE[state ?? ""] ?? "muted";
}

/** "42 s", "3 min 05 s", "2 h 07 min". */
export function durationText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
  return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")} min`;
}

/** Time from start to end (or to now while running). */
export function elapsedText(startIso: string | null | undefined, endIso: string | null | undefined, nowMs: number): string {
  if (!startIso) return "—";
  const start = Date.parse(startIso);
  const end = endIso ? Date.parse(endIso) : nowMs;
  if (!Number.isFinite(start) || !Number.isFinite(end)) return "—";
  return durationText((end - start) / 1000);
}

/** "5 min ago", "3 h ago", "2 d ago". */
export function ageText(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return "never";
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "—";
  const s = Math.max(0, (nowMs - t) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}
