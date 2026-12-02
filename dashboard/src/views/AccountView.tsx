import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, RefreshCw } from "lucide-react";
import { ApiClientError, formatError } from "../api/client";
import { v1, type AccountListResp } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { downloadCsv } from "../utils/csv";
import { HCell, HGrid } from "../components/ui";
import { Loading } from "../components/ui/States";

/**
 * Account overview (DASHBOARD_SPEC page 2): broker is the source of truth;
 * each block shows its own last-synced time + refresh; positions carry the
 * local-vs-broker reconciliation banner.
 */

type Tab = "holdings" | "positions" | "orders" | "trades";

function fmtSynced(iso: string | null | undefined): string {
  if (!iso) return "never";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const ageS = Math.max(0, Math.round((Date.now() - t) / 1000));
  const age = ageS < 60 ? `${ageS}s` : ageS < 3600 ? `${Math.round(ageS / 60)}m` : `${Math.round(ageS / 3600)}h`;
  return `${iso} (${age} ago)`;
}

function ageClass(iso: string | null | undefined): string {
  if (!iso) return "neg";
  const ageS = (Date.now() - Date.parse(iso)) / 1000;
  return ageS > 300 ? "neg" : ageS > 30 ? "amber" : "pos";
}

function shouldRetry(count: number, err: unknown): boolean {
  if (err instanceof ApiClientError && err.status === 412) return false;
  return count < 1;
}

function PreconditionNotice({
  err,
  syncPending,
  onSync,
}: {
  err: ApiClientError;
  syncPending: boolean;
  onSync: () => void;
}) {
  const needsSync = err.message.toLowerCase().includes("no cached");
  return (
    <div className="mono muted u-fs-chrome u-d-flex u-gap-10px u-ai-center">
      <span>{needsSync ? "No cached broker data yet — sync to load your account." : err.message}</span>
      {needsSync && (
        <button className="btn btn-xs btn-amber" disabled={syncPending} onClick={onSync}>
          <Download size={11} /> SYNC NOW
        </button>
      )}
    </div>
  );
}

/** One broker block (holdings / positions / orders / trades): its own synced-at, refresh, CSV and (positions) reconciliation banner. */
function AccountBlock({ block, syncAll }: { block: Tab; syncAll: { isPending: boolean; mutate: () => void } }) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const listQ = useQuery({
    queryKey: ["v1", "account", block],
    queryFn: () => v1.accountList(block, { limit: 200 }),
    refetchInterval: 60_000,
    retry: shouldRetry,
  });
  const refreshBlock = useMutation({
    mutationFn: () => v1.accountList(block, { refresh: true, limit: 200 }),
    onSuccess: () => {
      showToast(`${block} refreshed from broker`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "account", block] });
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const list: AccountListResp | undefined = listQ.data;
  const rows = list?.items ?? [];
  const recon = list?.reconciliation;

  const renderTable = () => {
    if (listQ.isPending) return <Loading />;
    if (listQ.isError) {
      if (listQ.error instanceof ApiClientError && listQ.error.errorCode === "PRECONDITION_FAILED") {
        return <PreconditionNotice err={listQ.error} syncPending={syncAll.isPending} onSync={() => syncAll.mutate()} />;
      }
      return <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />;
    }
    if (rows.length === 0) return <div className="mono muted">NO {block.toUpperCase()}.</div>;
    const cols = Object.keys(rows[0]).slice(0, 10);
    return (
      <div className="table-wrap u-maxh-420px u-ovy-auto">
        <table className="term-table">
          <thead>
            <tr>{cols.map((c) => <th key={c}>{c.replace(/([A-Z])/g, " $1").toUpperCase()}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {cols.map((c) => (
                  <td key={c} className={typeof r[c] === "number" ? "r mono" : "mono"}>
                    {r[c] === null || r[c] === undefined ? "—" : typeof r[c] === "object" ? JSON.stringify(r[c]) : String(r[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  };

  return (
    <div className="panel" data-testid={`account-${block}`}>
      <div className="panel-head">
        <span>{block.toUpperCase()}</span>
        <div className="row">
          <span className={`mono fs-micro ${ageClass(list?.synced_at)}`}>synced {fmtSynced(list?.synced_at)}</span>
          <button className="btn btn-xs" disabled={refreshBlock.isPending} onClick={() => refreshBlock.mutate()} title="Pull this block from the broker now">
            <RefreshCw size={11} />
          </button>
          <button className="btn btn-xs" disabled={rows.length === 0} onClick={() => downloadCsv(`${block}.csv`, rows)}>
            CSV
          </button>
        </div>
      </div>

      {/* reconciliation banner (positions block) */}
      {block === "positions" && recon && (
        <div className={`u-p-6px-10px u-bb-1px-solid-border${recon.status === "mismatch" ? " recon-mismatch" : ""}`}>
          <div className="u-d-flex u-gap-10px u-ai-center u-fw-wrap">
            <span className={`badge ${recon.status === "match" ? "badge-pos" : recon.status === "mismatch" ? "badge-neg" : "badge"}`}>
              {recon.status === "match" ? "RECONCILED · MATCH" : recon.status === "mismatch" ? "⚠ RECONCILIATION MISMATCH" : "NO LOCAL DEPLOYMENTS"}
            </span>
            <span className="mono muted fs-micro">
              local {recon.local_count} · broker {recon.broker_count} · {recon.checked_at}
            </span>
          </div>
          {recon.status === "mismatch" && (
            <div className="table-wrap u-mt-6px">
              <table className="term-table">
                <thead><tr><th>SYMBOL</th><th>SEC ID</th><th>LOCAL</th><th>BROKER</th><th>Δ</th></tr></thead>
                <tbody>
                  {recon.diffs.map((d) => (
                    <tr key={`${d.symbol}-${d.security_id}`}>
                      <td className="amber">{d.symbol}</td>
                      <td className="mono muted">{d.security_id || "—"}</td>
                      <td className="r mono">{d.local_qty}</td>
                      <td className="r mono">{d.broker_qty}</td>
                      <td className="r mono neg">{d.delta}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      <div className="panel-body">{renderTable()}</div>
    </div>
  );
}

/** Account page as a hierarchical grid (was a tab per broker block): funds lead, holdings beside positions, orders beside trades. */
export function AccountView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();

  const fundsQ = useQuery({
    queryKey: ["v1", "funds"],
    queryFn: () => v1.funds(),
    refetchInterval: 60_000,
    retry: shouldRetry,
  });
  const syncAll = useMutation({
    mutationFn: () => v1.syncAccount(),
    onSuccess: (r) => {
      showToast(`Full sync queued (${r.job_id})`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "jobs"] });
      window.setTimeout(() => {
        void qc.invalidateQueries({ queryKey: ["v1", "account"] });
        void qc.invalidateQueries({ queryKey: ["v1", "funds"] });
      }, 3_000);
    },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const funds = fundsQ.data?.funds ?? {};
  const sync = { isPending: syncAll.isPending, mutate: () => syncAll.mutate() };

  return (
    <HGrid>
      <HCell span={12}>
      <div className="panel">
        <div className="panel-head">
          <span>ACCOUNT OVERVIEW</span>
          <div className="row">
            <span className={`mono ${ageClass(fundsQ.data?.synced_at)}`} style={{ fontSize: "var(--fs-micro)" }}>
              funds synced {fmtSynced(fundsQ.data?.synced_at)}
            </span>
            <button className="btn btn-xs" onClick={() => void fundsQ.refetch()}>
              <RefreshCw size={11} />
            </button>
            <button className="btn btn-xs btn-amber" disabled={syncAll.isPending} onClick={() => syncAll.mutate()}>
              <Download size={11} /> SYNC ALL
            </button>
          </div>
        </div>
        <div className="panel-body u-d-flex u-gap-8px u-fw-wrap">
          {fundsQ.isPending && <Loading />}
          {fundsQ.isError &&
            (fundsQ.error instanceof ApiClientError && fundsQ.error.errorCode === "PRECONDITION_FAILED" ? (
              <PreconditionNotice err={fundsQ.error} syncPending={syncAll.isPending} onSync={() => syncAll.mutate()} />
            ) : (
              <ErrorCard err={fundsQ.error} onRetry={() => void fundsQ.refetch()} />
            ))}
          {fundsQ.data && Object.keys(funds).length === 0 && <div className="mono muted">EMPTY FUNDS PAYLOAD.</div>}
          {Object.entries(funds).map(([k, v]) =>
            typeof v === "number" || typeof v === "string" ? (
              <div className="kpi-box" key={k}>
                <div className="kpi-label">{k.replace(/([A-Z])/g, " $1").toUpperCase()}</div>
                <div className="kpi-val">{typeof v === "number" ? v.toLocaleString("en-IN") : v}</div>
              </div>
            ) : null,
          )}
        </div>
      </div>
      </HCell>
      <HCell span={7}><AccountBlock block="holdings" syncAll={sync} /></HCell>
      <HCell span={5}><AccountBlock block="positions" syncAll={sync} /></HCell>
      <HCell span={7}><AccountBlock block="orders" syncAll={sync} /></HCell>
      <HCell span={5}><AccountBlock block="trades" syncAll={sync} /></HCell>
    </HGrid>
  );
}
