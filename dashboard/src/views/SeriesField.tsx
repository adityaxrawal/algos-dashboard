import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";
import { parseSeriesNames, seriesError } from "./series";

const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;

/** Alt-data series the strategy reads via ctx.series() — comma separated, suggestions from what is stored (F6 → SERIES). */
export function SeriesField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const q = useQuery({ queryKey: ["v1", "data-series"], queryFn: v1.dataSeries });
  const names = parseSeriesNames(value);
  const err = seriesError(names);
  const have = new Set((q.data?.items ?? []).map((i) => i.name));
  const missing = names.filter((n) => q.data && !have.has(n));
  return (
    <label style={{ display: "flex", flexDirection: "column", gap: 3 }} data-testid="series-field">
      {lbl("ALT-DATA SERIES (comma separated; read with ctx.series(name) — values dated before each day only)")}
      <input className="input" list="series-names" placeholder="fii_net, dii_net" value={value} onChange={(e) => onChange(e.target.value)} data-testid="series-input" />
      <datalist id="series-names">{(q.data?.items ?? []).map((i) => <option key={i.name} value={i.name} />)}</datalist>
      {(err || missing.length > 0) && <span className="mono neg" style={{ fontSize: "var(--fs-micro)" }}>{err ?? `Not imported yet: ${missing.join(", ")} (F6 → DATA INTEGRITY → SERIES)`}</span>}
    </label>
  );
}
