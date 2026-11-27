import { useEffect, useRef } from "react";
import { AreaSeries, type Time } from "lightweight-charts";
import { mountTerminalChart, toChartTime } from "./chartUtils";

interface Props {
  series: { timestamp: string; equity: number }[];
  height?: number;
}

export function EquityDrawdownChart({ series, height = 240 }: Props) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || !series.length) return;

    const { chart, cleanup } = mountTerminalChart(el, height, false);

    const area = chart.addSeries(AreaSeries, {
      lineColor: "#FF9500",
      topColor: "rgba(255, 149, 0, 0.25)",
      bottomColor: "rgba(255, 149, 0, 0.01)",
      lineWidth: 2,
    });

    const pts = series
      .map((p) => ({
        time: toChartTime(p.timestamp),
        value: Number(p.equity),
      }))
      .filter((p) => Number.isFinite(Number(p.time)) && Number.isFinite(p.value))
      .sort((a, b) => Number(a.time) - Number(b.time));

    // Dedupe identical timestamps
    const deduped: { time: Time; value: number }[] = [];
    for (const p of pts) {
      if (deduped.length && deduped[deduped.length - 1].time === p.time) {
        deduped[deduped.length - 1] = p;
      } else {
        deduped.push(p);
      }
    }
    area.setData(deduped);
    chart.timeScale().fitContent();
    return cleanup;
  }, [series, height]);

  if (!series.length) {
    return (
      <div
        className="mono muted"
        style={{ height, display: "flex", alignItems: "center", justifyContent: "center", background: "#000" }}
      >
        NO EQUITY CURVE DATA
      </div>
    );
  }

  return <div ref={ref} style={{ width: "100%", height }} />;
}
