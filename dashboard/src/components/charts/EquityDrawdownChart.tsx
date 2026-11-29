import { useEffect, useRef } from "react";
import { AreaSeries, createSeriesMarkers, type SeriesMarker, type Time } from "lightweight-charts";
import { CHART_COLORS, mountTerminalChart, toChartTime } from "./chartUtils";

interface Props {
  series: { timestamp: string; equity: number }[];
  trades?: Record<string, unknown>[];
  showTradeMarkers?: boolean;
  /** Optional fixed height. When omitted the chart fills its container. */
  height?: number;
}

/**
 * Equity area series + a drawdown pane with optional trade entry/exit markers.
 * Drawdown is computed client-side from the returned equity points:
 *   dd[i] = (equity[i] - runningPeak[i]) / runningPeak[i] * 100   (<= 0)
 */
export function EquityDrawdownChart({ series, trades, showTradeMarkers = true, height }: Props) {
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

    let markerPlugin: ReturnType<typeof createSeriesMarkers<Time>> | null = null;
    if (showTradeMarkers && trades && trades.length > 0 && deduped.length > 0) {
      const minT = Number(deduped[0].time);
      const maxT = Number(deduped[deduped.length - 1].time);
      const rawMarkers: SeriesMarker<Time>[] = [];
      for (const tr of trades.slice(-200)) {
        const side = String(tr.side || "");
        const sym = String(tr.symbol || "");
        const net = tr.net_pnl != null ? Number(tr.net_pnl) : null;
        if (tr.entry_ts) {
          const t = toChartTime(String(tr.entry_ts));
          const tn = Number(t);
          if (Number.isFinite(tn) && tn >= minT && tn <= maxT) {
            rawMarkers.push({
              time: t,
              position: side === "SELL" ? "aboveBar" : "belowBar",
              shape: side === "SELL" ? "arrowDown" : "arrowUp",
              color: CHART_COLORS.cyan,
              text: `${side === "SELL" ? "S" : "B"} ${sym}`.trim(),
            });
          }
        }
        if (tr.exit_ts) {
          const t = toChartTime(String(tr.exit_ts));
          const tn = Number(t);
          if (Number.isFinite(tn) && tn >= minT && tn <= maxT) {
            const win = net != null && net >= 0;
            const pnlLabel =
              net != null && Number.isFinite(net)
                ? `${net >= 0 ? "+" : "-"}₹${Math.abs(net) >= 1000 ? `${(Math.abs(net) / 1000).toFixed(1)}k` : Math.round(Math.abs(net))}`
                : "EXIT";
            rawMarkers.push({
              time: t,
              position: "aboveBar",
              shape: "circle",
              color: win ? CHART_COLORS.up : CHART_COLORS.down,
              text: pnlLabel,
            });
          }
        }
      }
      rawMarkers.sort((a, b) => Number(a.time) - Number(b.time));
      if (rawMarkers.length > 0) {
        markerPlugin = createSeriesMarkers(equitySeries, rawMarkers);
      }
    }

    chart.timeScale().fitContent();
    return () => {
      markerPlugin?.setMarkers([]);
      cleanup();
    };
  }, [series, trades, showTradeMarkers, height]);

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
