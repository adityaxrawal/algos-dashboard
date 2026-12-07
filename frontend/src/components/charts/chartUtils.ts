import { ColorType, createChart, type IChartApi, type Time } from "lightweight-charts";

export function toChartTime(iso: string): Time {
  return Math.floor(Date.parse(iso) / 1000) as Time;
}

export { CHART_COLORS } from "./chartPalette";
import { CHART_COLORS } from "./chartPalette";

export function mountTerminalChart(
  el: HTMLElement,
  height: number,
  secondsVisible = false,
): { chart: IChartApi; cleanup: () => void } {
  const chart = createChart(el, {
    width: el.clientWidth,
    height,
    layout: {
      background: { type: ColorType.Solid, color: CHART_COLORS.bg },
      textColor: CHART_COLORS.text,
      fontFamily: "JetBrains Mono, ui-monospace, monospace",
      fontSize: 11.5,
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: CHART_COLORS.grid },
      horzLines: { color: CHART_COLORS.grid },
    },
    timeScale: {
      borderColor: CHART_COLORS.border,
      timeVisible: true,
      secondsVisible,
    },
    rightPriceScale: {
      borderColor: CHART_COLORS.border,
      scaleMargins: { top: 0.1, bottom: 0.25 },
    },
    crosshair: {
      vertLine: { color: CHART_COLORS.accent, width: 1, style: 2, labelBackgroundColor: CHART_COLORS.accent },
      horzLine: { color: CHART_COLORS.accent, width: 1, style: 2, labelBackgroundColor: CHART_COLORS.accent },
    },
  });

  const ro = new ResizeObserver(() => {
    chart.applyOptions({ width: el.clientWidth, height: el.clientHeight || height });
  });
  ro.observe(el);

  return {
    chart,
    cleanup: () => {
      ro.disconnect();
      chart.remove();
    },
  };
}
