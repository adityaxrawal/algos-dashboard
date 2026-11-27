import { useEffect, useRef } from "react";
import { AreaSeries, ColorType, createChart, type Time } from "lightweight-charts";

interface Props {
  series: { timestamp: string; equity: number }[];
  height?: number;
}

export function EquityDrawdownChart({ series, height = 240 }: Props) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || !series.length) return;

    const chart = createChart(el, {
      width: el.clientWidth,
      height,
      layout: {
        background: { type: ColorType.Solid, color: "#000000" },
        textColor: "#7C8B9E",
        fontFamily: "JetBrains Mono, monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: "#11161F" },
        horzLines: { color: "#11161F" },
      },
      timeScale: { borderColor: "#1E2633", timeVisible: true },
      rightPriceScale: { borderColor: "#1E2633" },
    });

    const area = chart.addSeries(AreaSeries, {
      lineColor: "#FF9500",
      topColor: "rgba(255, 149, 0, 0.25)",
      bottomColor: "rgba(255, 149, 0, 0.01)",
      lineWidth: 2,
    });

    const pts = series
      .map((p) => ({
        time: Math.floor(Date.parse(p.timestamp) / 1000) as Time,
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

    const ro = new ResizeObserver(() => {
      if (el) chart.applyOptions({ width: el.clientWidth });
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      chart.remove();
    };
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
