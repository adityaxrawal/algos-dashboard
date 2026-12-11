import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/errors";
import { v1, type CommandRun, type InstrumentV1 } from "../api/v1";
import { JobsPanel } from "../components/terminal/JobsPanel";
import { HCell, HGrid, SubTabs } from "../components/ui";
import { useUrlState } from "../hooks/useUrlState";
import { useCommandConsole } from "../store/commandConsole";
import { useTerminalStore } from "../store/terminalStore";
import { DATA_TAB_KEY, DATA_TABS, DEFAULT_DATA_TAB, parseDataTab, type DataTab } from "../utils/dataTabs";
import type { FixAction } from "../utils/dataFix";
import { istDate, istDateDaysAgo } from "../utils/istTime";
import { DataIntegrityPanel } from "./DataIntegrityPanel";
import { CandlesPanel } from "./data/CandlesPanel";
import { CommandsTab } from "./data/commands/CommandsTab";
import { CoveragePanel } from "./data/CoveragePanel";
import { DataQualityPanel, GapsPanel } from "./data/GapsQualityPanels";
import { HealthPanel } from "./data/HealthPanel";
import { IngestPanel } from "./data/IngestPanel";
import { Nifty500HistoryPanel } from "./data/Nifty500HistoryPanel";
import { DataSystemStrip } from "./data/DataSystemStrip";
import { SyncPanel } from "./data/SyncPanel";

const TABS = DATA_TABS.map((t) => ({ id: t.id as DataTab, label: t.label }));

function ExploreTab() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();

  const [ingestSymbols, setIngestSymbols] = useState<InstrumentV1[]>([]);
  const [tf, setTf] = useState<string>("5m");
  // M33.8: IST dates; the UTC date is still yesterday until 05:30 IST
  const [from, setFrom] = useState(() => istDateDaysAgo(30));
  const [to, setTo] = useState(() => istDate());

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
    </HGrid>
  );
}

/**
 * Market Data (F6) — docs/guides/dashboard.md page 4, in four tabs (M33.5): HEALTH (is the data current, the sync,
 * the system strip) · COMMANDS (run any data command) · EXPLORE (coverage, candles, gaps, quality, ingest) ·
 * INTEGRITY (corporate actions, universes, NIFTY 500 history). The tab is in the URL (`?f6=`).
 */
export function DataPipelineView() {
  const [raw, setRaw] = useUrlState(DATA_TAB_KEY, DEFAULT_DATA_TAB);
  const tab = parseDataTab(raw);
  const open = useCommandConsole((s) => s.open);
  const showRun = useCommandConsole((s) => s.showRun);

  const onFix = (fix: FixAction) => {
    open({ kind: "command", name: fix.command }, fix.fields);
    showRun(null);
    setRaw("commands");
  };
  const onStarted = (run: CommandRun) => {
    open({ kind: "command", name: run.command }, run.fields ?? {});
    showRun(run.job_id);
    setRaw("commands");
  };

  return (
    <div className="stack" data-testid="data-view" data-tab={tab}>
      <SubTabs tabs={TABS} active={tab} onChange={setRaw} hotkeys={false} />
      {tab === "health" && (
        <HGrid>
          <HCell span={12}><HealthPanel onFix={onFix} onStarted={onStarted} /></HCell>
          <SyncPanel />
          <DataSystemStrip />
        </HGrid>
      )}
      {tab === "commands" && <CommandsTab />}
      {tab === "explore" && <ExploreTab />}
      {tab === "integrity" && (
        <HGrid>
          <HCell span={12}><DataIntegrityPanel /></HCell>
          <HCell span={12}><Nifty500HistoryPanel /></HCell>
        </HGrid>
      )}
    </div>
  );
}
