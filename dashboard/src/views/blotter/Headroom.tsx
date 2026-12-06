import { Gauge, KpiStrip } from "../../components/ui";
import { useRiskHeadroom } from "../../hooks/useRiskHeadroom";
import { fmtDec } from "../../utils/decimalFormat";

/** Used-vs-limit gauges (daily loss, open positions, orders today); amber from 80 %, red at the limit. Shared with the top strip. */
export function Headroom() {
  const { gauges } = useRiskHeadroom();
  return (
    <KpiStrip>
      {gauges.map((g) => {
        const fmt = (v: string | null | undefined) => (g.unit === "inr" ? fmtDec(v, { inr: true, dp: 0 }) : fmtDec(v, { dp: 0 }));
        return (
          <div key={g.label} className="kpi-box">
            <Gauge label={g.label === "DAILY LOSS" ? "DAILY LOSS (realised + open)" : g.label} used={g.used} limit={g.limit} readout={`${fmt(g.used)} / ${fmt(g.limit)}`} />
          </div>
        );
      })}
    </KpiStrip>
  );
}
