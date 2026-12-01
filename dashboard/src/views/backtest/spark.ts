/** Inline-SVG sparkline helpers (no chart library). */

/** `x,y` pairs for a polyline: first value at x=0, last at x=w; min at the bottom, max at the top (inside `pad`). */
export function sparkPoints(values: number[], w: number, h: number, pad = 2): string {
  if (values.length < 2) return "";
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  return values
    .map((v, i) => {
      const x = (i / (values.length - 1)) * w;
      const y = hi === lo ? h / 2 : h - pad - ((v - lo) / span) * (h - 2 * pad);
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");
}

/** y of the zero line when the series crosses zero, else null. */
export function zeroLineY(values: number[], h: number, pad = 2): number | null {
  if (values.length < 2) return null;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  if (!(lo < 0 && hi > 0)) return null;
  return h - pad - ((0 - lo) / (hi - lo)) * (h - 2 * pad);
}
