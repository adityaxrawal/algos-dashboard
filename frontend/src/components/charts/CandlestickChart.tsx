import { useEffect, useRef } from "react";
import { CandlestickSeries, HistogramSeries, LineSeries } from "lightweight-charts";
import type { BarPoint } from "../../types/terminal";
import { CHART_COLORS, mountTerminalChart, toChartTime } from "./chartUtils";

interface Props {
  bars: BarPoint[];
  overlays?: Record<string, { time: string; value: number }[]>;
  /** Optional fixed height. When omitted the chart fills its container. */
  height?: number;
}

const OVERLAY_COLORS: Record<string, string> = {
  vwap: "#FF9500",
  vwap_upper: "#00E5FF",
  vwap_lower: "#00E5FF",
  bb_upper: "#A78BFA",
  bb_lower: "#A78BFA",
  kc_upper: "#FF9500",
  kc_lower: "#FF9500",
  ema_20: "#00E5FF",
  ema_50: "#FF9500",
};

const NO_OVERLAYS: NonNullable<Props["overlays"]> = {};

export function CandlestickChart({ bars, overlays = NO_OVERLAYS, height }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    // Fill the container when no explicit height is given.
    const h = height ?? (el.clientHeight || 320);
    const { chart, cleanup } = mountTerminalChart(el, h, false);

    const candles = chart.addSeries(CandlestickSeries, {
      upColor: CHART_COLORS.up,
      downColor: CHART_COLORS.down,
      borderUpColor: CHART_COLORS.up,
      borderDownColor: CHART_COLORS.down,
      wickUpColor: CHART_COLORS.up,
      wickDownColor: CHART_COLORS.down,
    });

    const mapped = bars
      .map((b) => ({
        time: toChartTime(b.time),
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
        volume: Number(b.volume) || 0,
        // M32: provisional (live, not yet official) bars are hollow amber
        ...(b.provisional ? { color: "rgba(0, 0, 0, 0)", borderColor: CHART_COLORS.accent, wickColor: CHART_COLORS.accent } : {}),
      }))
      .sort((a, b) => Number(a.time) - Number(b.time));
    candles.setData(mapped);

    // Volume histogram pinned to the bottom ~20% on its own price scale,
    // colored by the bar's direction (same semantics as the candles).
    const volSeries = chart.addSeries(HistogramSeries, {
      priceScaleId: "vol",
      priceFormat: { type: "volume" },
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale("vol").applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });
    volSeries.setData(
      mapped.map((b) => ({
        time: b.time,
        value: b.volume,
        color: b.close >= b.open ? "rgba(0, 200, 83, 0.45)" : "rgba(255, 61, 87, 0.45)",
      }))
    );

    Object.entries(overlays).forEach(([key, pts]) => {
      if (!pts?.length) return;
      const line = chart.addSeries(LineSeries, {
        color: OVERLAY_COLORS[key] || CHART_COLORS.cyan,
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      line.setData(
        pts
          .map((p) => ({ time: toChartTime(p.time), value: p.value }))
          .sort((a, b) => Number(a.time) - Number(b.time))
      );
    });

    chart.timeScale().fitContent();
    return cleanup;
  }, [bars, overlays, height]);

  if (!bars.length) {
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
        NO BARS IN STORE FOR THIS SYMBOL/TIMEFRAME
      </div>
    );
  }

  return <div ref={containerRef} className="chart-fill" style={height ? { height } : undefined} />;
}
