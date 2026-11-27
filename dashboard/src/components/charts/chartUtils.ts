import { ColorType, createChart, type IChartApi, type Time } from "lightweight-charts";

export function toChartTime(iso: string): Time {
  return Math.floor(Date.parse(iso) / 1000) as Time;
}

export function mountTerminalChart(
  el: HTMLElement,
  height: number,
  secondsVisible = false,
): { chart: IChartApi; cleanup: () => void } {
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
      secondsVisible,
    },
    rightPriceScale: { borderColor: "#1E2633" },
  });

  const ro = new ResizeObserver(() => {
    chart.applyOptions({ width: el.clientWidth });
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
