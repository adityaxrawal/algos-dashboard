import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { TIMEFRAMES, v1 } from "../../api/v1";
import { HCell } from "../../components/ui";
import { DataTable } from "../../components/ui/DataTable";

type GapInput = { symbol: string; timeframe: string; gap_start: string; gap_end: string };

/** Gap scanner panel with one-click ingest prefill. */
export function GapsPanel({ onFill }: { onFill: (gap: GapInput) => void }) {
  const [gapTf, setGapTf] = useState<string>("5m");
  const [gapSym, setGapSym] = useState<string>("");
  const gapsQ = useQuery({
    queryKey: ["v1", "gaps", gapTf, gapSym],
    queryFn: () => v1.gaps({ timeframe: gapTf, symbol: gapSym || undefined }),
  });

  return (
    <HCell span={6}>
      <div className="panel">
        <div className="panel-head">
          <span>GAPS</span>
          <div className="u-d-flex u-gap-6px">
            <label className="u-d-flex u-gap-4px u-ai-center"><span className="muted mono fs-micro">SYMBOL</span>
              <input className="input u-w-110px" placeholder="optional" value={gapSym} onChange={(e) => setGapSym(e.target.value.toUpperCase())} /></label>
            <select className="select" value={gapTf} onChange={(e) => setGapTf(e.target.value)}>
              {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </div>
        </div>
        <div className="panel-body u-maxh-260px u-ovy-auto">
          {gapsQ.isPending && <div className="mono muted">SCANNING…</div>}
          <DataTable
            query={gapsQ}
            wrapClassName="table-wrap"
            items={gapsQ.data?.items}
            emptyText="NO GAPS — coverage is contiguous (within calendar years 2024+)."
            headers={["SYMBOL", "KIND", "FROM", "TO", "MISSING", ""]}
            renderRow={(g, i) => (
              <tr key={`${g.symbol}-${g.gap_start}-${i}`}>
                <td className="amber">{g.symbol}</td>
                <td className={g.kind === "missing_day" ? "neg" : "cyan"}>{g.kind}</td>
                <td className="mono">{g.gap_start}</td>
                <td className="mono">{g.gap_end}</td>
                <td className="r">{g.missing_bars}</td>
                <td><button className="btn btn-xs" onClick={() => onFill(g)}>FILL</button></td>
              </tr>
            )}
          />
        </div>
      </div>
    </HCell>
  );
}

const QUALITY_CHECKS = ["ohlc_violation", "non_positive_price", "zero_volume", "duplicate_timestamp", "misaligned_bucket"];
const SEV_CLS: Record<string, string> = { error: "neg", warning: "amber" };

type QualityItem = { ts: string; check: string; severity: string; detail: string };

function QualityPassNote({ items, checksRun }: { items: QualityItem[] | undefined; checksRun: string[] | undefined }) {
  if (!items || items.length > 0) return null;
  return <div className="mono pos">PASS — 0 FINDINGS ({(checksRun ?? []).join(", ")})</div>;
}

function QualityStatusBanner({
  qSym,
  isPending,
  items,
  checksRun,
}: {
  qSym: string;
  isPending: boolean;
  items: QualityItem[] | undefined;
  checksRun: string[] | undefined;
}) {
  if (qSym.trim().length === 0) return <div className="mono muted">PICK A SYMBOL (or click a coverage cell).</div>;
  if (isPending) return <div className="mono muted">SCANNING…</div>;
  return <QualityPassNote items={items} checksRun={checksRun} />;
}

function nonEmptyQualityItems(data: { items: QualityItem[] } | undefined) {
  return data && data.items.length > 0 ? data.items : undefined;
}

function QualityTable({ qualityQ, qSym }: { qualityQ: { isPending: boolean; isError: boolean; error: unknown; refetch: () => Promise<unknown>; data?: { items: QualityItem[]; checks_run: string[] } }; qSym: string }) {
  const data = qualityQ.data;
  return (
    <div className="panel-body u-maxh-260px u-ovy-auto">
      <QualityStatusBanner qSym={qSym} isPending={qualityQ.isPending} items={data?.items} checksRun={data?.checks_run} />
      <DataTable
        query={qualityQ}
        wrapClassName="table-wrap"
        items={nonEmptyQualityItems(data)}
        headers={["TS (UTC)", "CHECK", "SEV", "DETAIL"]}
        renderRow={(f, i) => (
          <tr key={`${f.check}-${f.ts}-${i}`}>
            <td className="mono">{f.ts}</td>
            <td className="cyan">{f.check}</td>
            <td className={SEV_CLS[f.severity] ?? "muted"}>{f.severity}</td>
            <td className="mono muted">{f.detail}</td>
          </tr>
        )}
      />
    </div>
  );
}

/** Per-symbol bar quality checks panel. */
export function DataQualityPanel({
  qSym,
  setQSym,
  qTf,
  setQTf,
}: {
  qSym: string;
  setQSym: (v: string) => void;
  qTf: string;
  setQTf: (v: string) => void;
}) {
  const [qCheck, setQCheck] = useState<string>("");
  const qualityQ = useQuery({
    queryKey: ["v1", "quality", qSym, qTf, qCheck],
    queryFn: () => v1.quality({ symbol: qSym, timeframe: qTf, check: qCheck || undefined, limit: 200 }),
    enabled: qSym.trim().length > 0,
  });

  return (
    <HCell span={6}>
      <div className="panel">
        <div className="panel-head">
          <span>DATA QUALITY</span>
          <div className="u-d-flex u-gap-6px">
            <label className="u-d-flex u-gap-4px u-ai-center"><span className="muted mono fs-micro">SYMBOL</span>
              <input className="input u-w-110px" placeholder="e.g. RELIANCE" value={qSym} onChange={(e) => setQSym(e.target.value.toUpperCase())} /></label>
            <select className="select" value={qTf} onChange={(e) => setQTf(e.target.value)}>
              {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
            <select className="select" value={qCheck} onChange={(e) => setQCheck(e.target.value)}>
              <option value="">ALL CHECKS</option>
              {QUALITY_CHECKS.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </div>
        </div>
        <QualityTable qualityQ={qualityQ} qSym={qSym} />
      </div>
    </HCell>
  );
}
