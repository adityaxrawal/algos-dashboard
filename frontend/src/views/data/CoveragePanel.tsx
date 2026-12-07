import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { TIMEFRAMES, v1 } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { HCell } from "../../components/ui";
import { Loading } from "../../components/ui/States";
import { fmtNum } from "../../utils/format";

type CoverageCellItem = NonNullable<Awaited<ReturnType<typeof v1.coverage>>>["cells"][number];

function CoverageTable({
  syms,
  byKey,
  onSelectCell,
}: {
  syms: string[];
  byKey: Map<string, CoverageCellItem>;
  onSelectCell: (sym: string, tf: string) => void;
}) {
  return (
    <div className="table-wrap">
      <table className="term-table">
        <thead>
          <tr><th>SYMBOL</th>{TIMEFRAMES.map((t) => <th key={t}>{t.toUpperCase()}</th>)}</tr>
        </thead>
        <tbody>
          {syms.map((sym) => (
            <tr key={sym}>
              <td className="amber">{sym}</td>
              {TIMEFRAMES.map((t) => {
                const cell = byKey.get(`${sym}|${t}`);
                return (
                  <td key={t} className={cell ? "cyan" : "muted"}>
                    {cell ? (
                      <button className="btn btn-xs" title={`${cell.first_ts} → ${cell.last_ts}`} onClick={() => onSelectCell(sym, t)}>
                        {fmtNum(cell.bar_count, 0)}
                      </button>
                    ) : "—"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const SOURCE_META = {
  table: { label: "BOOKKEEPING", btnCls: "btn-amber", btnText: "RE-SCAN" },
  scan: { label: "PARQUET SCAN", btnCls: "", btnText: "TABLE" },
} as const;

function CoverageHeader({
  coverageSource,
  generatedAt,
  onToggle,
}: {
  coverageSource: "table" | "scan";
  generatedAt: string | undefined;
  onToggle: () => void;
}) {
  const { label, btnCls, btnText } = SOURCE_META[coverageSource];
  return (
    <div className="panel-head">
      <span>COVERAGE ({label})</span>
      <div className="row">
        <span className="muted mono fs-micro">{generatedAt ?? ""}</span>
        <button className={`btn btn-xs ${btnCls}`} onClick={onToggle} title="Toggle bookkeeping table vs live parquet scan">
          <RefreshCw size={11} /> {btnText}
        </button>
      </div>
    </div>
  );
}

function CoverageBody({
  isPending,
  isError,
  error,
  onRetry,
  syms,
  byKey,
  onSelectCell,
}: {
  isPending: boolean;
  isError: boolean;
  error: unknown;
  onRetry: () => void;
  syms: string[];
  byKey: Map<string, CoverageCellItem>;
  onSelectCell: (sym: string, tf: string) => void;
}) {
  if (isPending) return <Loading />;
  if (isError) return <ErrorCard err={error} onRetry={onRetry} />;
  if (syms.length === 0) {
    return <div className="mono muted">NO DATA — queue an ingest below, or run an instrument sync.</div>;
  }
  return <CoverageTable syms={syms} byKey={byKey} onSelectCell={onSelectCell} />;
}

/** Coverage heatmap across ingested symbols and timeframes. */
export function CoveragePanel({ onSelectCell }: { onSelectCell: (sym: string, tf: string) => void }) {
  const [coverageSource, setCoverageSource] = useState<"table" | "scan">("table");
  const coverageQ = useQuery({
    queryKey: ["v1", "coverage", coverageSource],
    queryFn: () => v1.coverage({ source: coverageSource }),
  });

  const coverageRows = useMemo(() => {
    const cells = coverageQ.data?.cells ?? [];
    const syms = Array.from(new Set(cells.map((c) => c.symbol))).sort();
    const byKey = new Map(cells.map((c) => [`${c.symbol}|${c.timeframe}`, c]));
    return { syms, byKey };
  }, [coverageQ.data]);

  const toggleSource = () => setCoverageSource((s) => (s === "table" ? "scan" : "table"));
  return (
    <HCell span={8}>
      <div className="panel">
        <CoverageHeader coverageSource={coverageSource} generatedAt={coverageQ.data?.generated_at} onToggle={toggleSource} />
        <div className="panel-body">
          <CoverageBody
            isPending={coverageQ.isPending}
            isError={coverageQ.isError}
            error={coverageQ.error}
            onRetry={() => void coverageQ.refetch()}
            syms={coverageRows.syms}
            byKey={coverageRows.byKey}
            onSelectCell={onSelectCell}
          />
        </div>
      </div>
    </HCell>
  );
}
