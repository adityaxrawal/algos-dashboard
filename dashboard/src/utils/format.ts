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

/** Shift an ISO YYYY-MM-DD date backwards by `monthsBack` calendar months with month-end clamping. */
export function shiftIsoDate(anchorIso: string, monthsBack: number): string {
  const [yStr, mStr, dStr] = anchorIso.slice(0, 10).split("-");
  const y = Number(yStr);
  const m = Number(mStr);
  const d = Number(dStr);
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) {
    return anchorIso;
  }
  const totalMonths = y * 12 + (m - 1) - monthsBack;
  const targetYear = Math.floor(totalMonths / 12);
  const targetMonth = ((totalMonths % 12) + 12) % 12 + 1;
  const lastDay = new Date(Date.UTC(targetYear, targetMonth, 0)).getUTCDate();
  const clampedDay = Math.min(d, lastDay);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${targetYear}-${pad(targetMonth)}-${pad(clampedDay)}`;
}

export function shiftIsoDays(anchorIso: string, daysBack: number): string {
  const dt = new Date(`${anchorIso.slice(0, 10)}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() - daysBack);
  return dt.toISOString().slice(0, 10);
}
