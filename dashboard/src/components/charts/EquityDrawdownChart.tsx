import { useEffect, useRef } from "react";
import { AreaSeries, type Time } from "lightweight-charts";
import { CHART_COLORS, mountTerminalChart, toChartTime } from "./chartUtils";

interface Props {
  series: { timestamp: string; equity: number }[];
  /** Optional fixed height. When omitted the chart fills its container. */
  height?: number;
}

/**
 * Equity area series + a drawdown pane.
 * Drawdown is computed client-side from the returned equity points:
 *   dd[i] = (equity[i] - runningPeak[i]) / runningPeak[i] * 100   (<= 0)
 */
export function EquityDrawdownChart({ series, height }: Props) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || !series.length) return;

    const h = height ?? (el.clientHeight || 240);
    const { chart, cleanup } = mountTerminalChart(el, h, false);
    chart.applyOptions({
      leftPriceScale: {
        visible: true,
        borderColor: CHART_COLORS.border,
        scaleMargins: { top: 0.72, bottom: 0 },
      },
    });

    const equitySeries = chart.addSeries(AreaSeries, {
      lineColor: CHART_COLORS.accent,
      topColor: "rgba(255, 149, 0, 0.25)",
      bottomColor: "rgba(255, 149, 0, 0.01)",
      lineWidth: 2,
    });

    // Drawdown series pinned to the left price scale (<= 0%) so its label never collides with equity.
    const ddSeries = chart.addSeries(AreaSeries, {
      lineColor: CHART_COLORS.down,
      topColor: "rgba(255, 61, 87, 0.35)",
      bottomColor: "rgba(255, 61, 87, 0.02)",
      lineWidth: 1,
      priceScaleId: "left",
      priceFormat: {
        type: "custom",
        formatter: (v: number) => `${v.toFixed(2)}%`,
      },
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
    equitySeries.setData(deduped);

    // Running-peak drawdown in percent (<= 0).
    let peak = Number.NEGATIVE_INFINITY;
    const dd = deduped.map((p) => {
      peak = Math.max(peak, p.value);
      const pct = peak > 0 ? ((p.value - peak) / peak) * 100 : 0;
      return { time: p.time, value: pct };
    });
    ddSeries.setData(dd);

    chart.timeScale().fitContent();
    return cleanup;
  }, [series, height]);

  if (!series.length) {
    return (
      <div
        className="mono muted"
        style={{
          height: height ?? "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "var(--bg-canvas)",
        }}
      >
        NO EQUITY CURVE DATA
      </div>
    );
  }

  return <div ref={ref} className="chart-fill" style={height ? { height } : undefined} />;
}
