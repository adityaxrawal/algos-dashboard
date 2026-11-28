export function fmtINR(val: number | null | undefined, decimals = 0): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const sign = val < 0 ? "-" : "";
  const abs = Math.abs(val);
  return `${sign}₹${abs.toLocaleString("en-IN", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`;
}

export function fmtNum(val: number | null | undefined, decimals = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return val.toLocaleString("en-IN", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

export function fmtPct(val: number | null | undefined, decimals = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(decimals)}%`;
}

export function fmtAge(isoTs: string | null | undefined): string {
  if (!isoTs) return "—";
  const t = new Date(isoTs).getTime();
  if (!Number.isFinite(t)) return "—";
  const diffS = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (diffS < 60) return `${diffS}s`;
  if (diffS < 3600) return `${Math.floor(diffS / 60)}m`;
  if (diffS < 86400) return `${Math.floor(diffS / 3600)}h`;
  return `${Math.floor(diffS / 86400)}d`;
}

export function getISTClock(atMs?: number): { timeStr: string; phase: "PRE-OPEN" | "LIVE" | "SQUARE-OFF" | "CLOSED" } {
  const now = new Date(atMs ?? Date.now());
  const ist = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const hh = ist.getHours();
  const mm = ist.getMinutes();
  const ss = ist.getSeconds();
  const mins = hh * 60 + mm;
  const day = ist.getDay();
  const pad = (n: number) => String(n).padStart(2, "0");
  const timeStr = `${pad(hh)}:${pad(mm)}:${pad(ss)} IST`;

  if (day === 0 || day === 6) return { timeStr, phase: "CLOSED" };
  if (mins >= 9 * 60 && mins < 9 * 60 + 15) return { timeStr, phase: "PRE-OPEN" };
  if (mins >= 9 * 60 + 15 && mins < 15 * 60) return { timeStr, phase: "LIVE" };
  if (mins >= 15 * 60 && mins < 15 * 60 + 30) return { timeStr, phase: "SQUARE-OFF" };
  return { timeStr, phase: "CLOSED" };
}
