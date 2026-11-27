import { useEffect, useRef } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  LineSeries,
  type Time,
} from "lightweight-charts";
import type { BarPoint } from "../../types/terminal";

interface Props {
  bars: BarPoint[];
  overlays?: Record<string, { time: string; value: number }[]>;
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

function toChartTime(iso: string): Time {
  const ms = Date.parse(iso);
  return Math.floor(ms / 1000) as Time;
}

export function CandlestickChart({ bars, overlays = {}, height = 340 }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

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
      timeScale: {
        borderColor: "#1E2633",
        timeVisible: true,
        secondsVisible: false,
      },
      rightPriceScale: { borderColor: "#1E2633" },
    });

    const candles = chart.addSeries(CandlestickSeries, {
      upColor: "#00C853",
      downColor: "#FF3D57",
      borderUpColor: "#00C853",
      borderDownColor: "#FF3D57",
      wickUpColor: "#00C853",
      wickDownColor: "#FF3D57",
    });

    const mapped = bars
      .map((b) => ({
        time: toChartTime(b.time),
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }))
      .sort((a, b) => Number(a.time) - Number(b.time));
    candles.setData(mapped);

    Object.entries(overlays).forEach(([key, pts]) => {
      if (!pts?.length) return;
      const line = chart.addSeries(LineSeries, {
        color: OVERLAY_COLORS[key] || "#00E5FF",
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

    const ro = new ResizeObserver(() => {
      if (el) chart.applyOptions({ width: el.clientWidth });
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [bars, overlays, height]);

  if (!bars.length) {
    return (
      <div
        className="mono muted"
        style={{ height, display: "flex", alignItems: "center", justifyContent: "center", background: "#000" }}
      >
        NO BARS IN STORE FOR THIS SYMBOL/TIMEFRAME
      </div>
    );
  }

  return <div ref={containerRef} style={{ width: "100%", height }} />;
}
