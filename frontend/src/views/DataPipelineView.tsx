import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/errors";
import { v1, type InstrumentV1 } from "../api/v1";
import { JobsPanel } from "../components/terminal/JobsPanel";
import { HCell, HGrid } from "../components/ui";
import { useTerminalStore } from "../store/terminalStore";
import { DataIntegrityPanel } from "./DataIntegrityPanel";
import { CandlesPanel } from "./data/CandlesPanel";
import { CoveragePanel } from "./data/CoveragePanel";
import { DataQualityPanel, GapsPanel } from "./data/GapsQualityPanels";
import { HealthPanel } from "./data/HealthPanel";
import { IngestPanel } from "./data/IngestPanel";
import { Nifty500HistoryPanel } from "./data/Nifty500HistoryPanel";
import { DataSystemStrip } from "./data/DataSystemStrip";
import { SyncPanel } from "./data/SyncPanel";

/**
 * Market Data manager (F6) — docs/guides/dashboard.md page 4:
 * coverage heatmap, ingest jobs (progress/cancel/resume/retry), gap detection,
 * quality checks, and candlestick preview.
 */
export function DataPipelineView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();

  const [ingestSymbols, setIngestSymbols] = useState<InstrumentV1[]>([]);
  const [tf, setTf] = useState<string>("5m");
  const [from, setFrom] = useState(() => new Date(Date.now() - 30 * 864e5).toISOString().slice(0, 10));
  const [to, setTo] = useState(() => new Date().toISOString().slice(0, 10));

  const [qSym, setQSym] = useState<string>("");
  const [qTf, setQTf] = useState<string>("5m");
  const [chSym, setChSym] = useState<string>("");
  const [chTf, setChTf] = useState<string>("5m");

  const fillFromGap = async (gap: { symbol: string; timeframe: string; gap_start: string; gap_end: string }) => {
    try {
      const res = await qc.fetchQuery({
        queryKey: ["v1", "instruments", gap.symbol],
        queryFn: () => v1.instruments({ q: gap.symbol, limit: 20 }),
        staleTime: 30_000,
      });
      const hit = res.items.find((i) => i.symbol === gap.symbol.toUpperCase());
      if (!hit) {
        showToast("Instrument not in master — run SYNC MASTER first", "err");
        return;
      }
      setIngestSymbols((prev) => (prev.some((p) => p.instrument_id === hit.instrument_id) ? prev : [...prev, hit]));
      setFrom(gap.gap_start.slice(0, 10));
      setTo(gap.gap_end.slice(0, 10));
      setTf(gap.timeframe);
      showToast(`Prefilled ingest for ${gap.symbol} (${gap.gap_start.slice(0, 10)} → ${gap.gap_end.slice(0, 10)})`, "ok");
    } catch (err) {
      showToast(formatError(err), "err");
    }
  };

  return (
    <HGrid>
      <HCell span={12}><HealthPanel /></HCell>
      <SyncPanel />
      <DataSystemStrip />
      <CoveragePanel onSelectCell={(sym, t) => { setChSym(sym); setChTf(t); setQSym(sym); setQTf(t); }} />
      <IngestPanel
        ingestSymbols={ingestSymbols}
        setIngestSymbols={setIngestSymbols}
        tf={tf}
        setTf={setTf}
        from={from}
        setFrom={setFrom}
        to={to}
        setTo={setTo}
      />
      <CandlesPanel chSym={chSym} setChSym={setChSym} chTf={chTf} setChTf={setChTf} />
      <HCell span={4}>
        <div className="panel">
          <div className="panel-head">
            <span>JOBS</span>
            <button className="btn btn-xs" onClick={() => qc.invalidateQueries({ queryKey: ["v1", "jobs"] })}>
              REFRESH
            </button>
          </div>
          <JobsPanel maxHeight={320} />
        </div>
      </HCell>
      <GapsPanel onFill={(g) => void fillFromGap(g)} />
      <DataQualityPanel qSym={qSym} setQSym={setQSym} qTf={qTf} setQTf={setQTf} />
      <HCell span={12}><DataIntegrityPanel /></HCell>
      <HCell span={12}><Nifty500HistoryPanel /></HCell>
    </HGrid>
  );
}
