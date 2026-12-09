import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { TIMEFRAMES, v1 } from "../../api/v1";
import { CandlestickChart } from "../../components/charts/CandlestickChart";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { HCell } from "../../components/ui";
import { Loading } from "../../components/ui/States";
import type { BarPoint } from "../../types/terminal";
import { mergeLiveBars } from "../../utils/dataSync";

function CandlesChartArea({
  hasData,
  chartBars,
  chSym,
  chTf,
}: {
  hasData: boolean;
  chartBars: BarPoint[];
  chSym: string;
  chTf: string;
}) {
  if (chartBars.length > 0) return <CandlestickChart bars={chartBars} />;
  if (hasData) return <div className="mono muted u-p-12px">NO CANDLES for {chSym}/{chTf}.</div>;
  return null;
}

function CandlesBody({
  hasSym,
  chSym,
  chTf,
  isPending,
  isError,
  error,
  hasData,
  chartBars,
  onRetry,
}: {
  hasSym: boolean;
  chSym: string;
  chTf: string;
  isPending: boolean;
  isError: boolean;
  error: unknown;
  hasData: boolean;
  chartBars: BarPoint[];
  onRetry: () => void;
}) {
  if (!hasSym) return <div className="mono muted u-p-12px">PICK A SYMBOL (coverage cell click works).</div>;
  if (isPending) return <Loading />;
  if (isError) return <div className="u-p-12px"><ErrorCard err={error} onRetry={onRetry} /></div>;
  return <CandlesChartArea hasData={hasData} chartBars={chartBars} chSym={chSym} chTf={chTf} />;
}

/** Interactive candlestick preview for stored market data bars. */
export function CandlesPanel({
  chSym,
  setChSym,
  chTf,
  setChTf,
}: {
  chSym: string;
  setChSym: (v: string) => void;
  chTf: string;
  setChTf: (v: string) => void;
}) {
  const [chLimit, setChLimit] = useState<number>(300);
  const hasSym = chSym.trim().length > 0;
  const candlesQ = useQuery({
    queryKey: ["v1", "candles", chSym, chTf, chLimit],
    queryFn: () => v1.candles({ symbol: chSym, timeframe: chTf, limit: chLimit }),
    enabled: hasSym,
  });

  // M32: on 1m, today's minutes not yet official come from live capture (SYN-07), drawn hollow
  const liveQ = useQuery({
    queryKey: ["v1", "live-bars", chSym],
    queryFn: () => v1.liveBars({ symbol: chSym }),
    enabled: hasSym && chTf === "1m",
    refetchInterval: 60_000,
    retry: false,
  });

  const chartBars: BarPoint[] = useMemo(
    () =>
      mergeLiveBars(
        (candlesQ.data?.items ?? []).map((c) => ({
          time: c.ts, open: Number(c.open), high: Number(c.high),
          low: Number(c.low), close: Number(c.close), volume: c.volume,
        })),
        chTf === "1m" ? liveQ.data?.items : undefined,
      ),
    [candlesQ.data, liveQ.data, chTf],
  );
  const provisional = chartBars.filter((b) => b.provisional).length;

  return (
    <HCell span={8}>
      <div className="panel u-d-flex u-fd-column">
        <div className="panel-head">
          <span>CANDLES {chSym ? `(${chSym} · ${chTf})` : ""}{provisional > 0 && <span className="amber" title="Live bars not yet replaced by the official EOD fetch are drawn hollow"> · {provisional} PROVISIONAL</span>}</span>
          <div className="row">
            <Search size={11} className="muted" />
            <label className="u-d-flex u-gap-4px u-ai-center"><span className="muted mono fs-micro">SYMBOL</span>
              <input className="input u-w-110px" placeholder="e.g. RELIANCE" value={chSym} onChange={(e) => setChSym(e.target.value.toUpperCase())} /></label>
            <select className="select" value={chTf} onChange={(e) => setChTf(e.target.value)}>
              {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
            <select className="select" value={chLimit} onChange={(e) => setChLimit(Number(e.target.value))}>
              {[100, 300, 500, 1000].map((n) => <option key={n} value={n}>{n} bars</option>)}
            </select>
          </div>
        </div>
        <div className={`panel-body chart-fill u-p-0 u-flex-1${hasSym ? " u-minh-300px" : ""}`}>
          <CandlesBody
            hasSym={hasSym} chSym={chSym} chTf={chTf}
            isPending={candlesQ.isPending} isError={candlesQ.isError} error={candlesQ.error}
            hasData={Boolean(candlesQ.data)} chartBars={chartBars} onRetry={() => void candlesQ.refetch()}
          />
        </div>
      </div>
    </HCell>
  );
}
