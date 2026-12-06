import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { TIMEFRAMES, v1 } from "../../api/v1";
import { HCell } from "../../components/ui";
import { useSyncInstrumentsMutation } from "../../hooks/useSyncInstrumentsMutation";
import { fmtNum } from "../../utils/format";

type StatusData = Awaited<ReturnType<typeof v1.status>>;

function StatusKpis({ st }: { st: StatusData | undefined }) {
  const byTf = st?.data.symbols_with_files ?? {};
  return (
    <div className="panel-body u-d-flex u-gap-8px u-fw-wrap">
      <div className="kpi-box"><div className="kpi-label">INSTRUMENTS</div><div className="kpi-val">{fmtNum(st?.instruments.rows ?? 0, 0)}</div></div>
      <div className="kpi-box"><div className="kpi-label">COVERAGE CELLS</div><div className="kpi-val">{fmtNum(st?.data.coverage_cells ?? 0, 0)}</div></div>
      {TIMEFRAMES.map((t) => (
        <div className="kpi-box" key={t}>
          <div className="kpi-label">{t.toUpperCase()} FILES</div>
          <div className="kpi-val">{byTf[t] ?? 0}</div>
        </div>
      ))}
    </div>
  );
}

/** System-level market data status strip and instrument master sync trigger. */
export function DataSystemStrip() {
  const statusQ = useQuery({ queryKey: ["v1", "status"], queryFn: v1.status, refetchInterval: 15_000 });
  const syncM = useSyncInstrumentsMutation("Instrument master sync queued", () => void statusQ.refetch());
  const st = statusQ.data;
  const credsOk = Boolean(st?.dhan.credentials_configured);
  return (
    <HCell span={12}>
      <div className="panel">
        <div className="panel-head">
          <span>MARKET DATA — SYSTEM</span>
          <div className="u-d-flex u-gap-6px">
            <span className={`badge ${credsOk ? "badge-pos" : "badge-neg"}`}>DHAN {credsOk ? "CONFIGURED" : "MISSING"}</span>
            <span className="badge">SCHEMA v{st?.db.schema_version ?? "…"}</span>
            <button className="btn btn-xs" disabled={syncM.isPending} onClick={() => syncM.mutate()}>
              <Download size={11} /> SYNC MASTER
            </button>
          </div>
        </div>
        <StatusKpis st={st} />
      </div>
    </HCell>
  );
}
