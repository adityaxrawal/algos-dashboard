import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, RefreshCw } from "lucide-react";
import { ApiClientError, formatError } from "../api/client";
import { v1, type AccountListResp } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { downloadCsv } from "../utils/csv";

/**
 * Account overview (DASHBOARD_SPEC page 2): broker is the source of truth;
 * each block shows its own last-synced time + refresh; positions carry the
 * local-vs-broker reconciliation banner.
 */

type Tab = "holdings" | "positions" | "orders" | "trades";
const TABS: Tab[] = ["holdings", "positions", "orders", "trades"];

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
    <div className="mono muted" style={{ fontSize: "var(--fs-chrome)", display: "flex", gap: 10, alignItems: "center" }}>
      <span>{needsSync ? "No cached broker data yet — sync to load your account." : err.message}</span>
      {needsSync && (
        <button className="btn btn-xs btn-amber" disabled={syncPending} onClick={onSync}>
          <Download size={11} /> SYNC NOW
        </button>
      )}
    </div>
  );
}

export function AccountView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const [tab, setTab] = useState<Tab>("holdings");

  const fundsQ = useQuery({
    queryKey: ["v1", "funds"],
    queryFn: () => v1.funds(),
    refetchInterval: 60_000,
    retry: shouldRetry,
  });
  const listQ = useQuery({
    queryKey: ["v1", "account", tab],
    queryFn: () => v1.accountList(tab, { limit: 200 }),
    refetchInterval: 60_000,
    retry: shouldRetry,
  });

  const refreshBlock = useMutation({
    mutationFn: (block: Tab) => v1.accountList(block, { refresh: true, limit: 200 }),
    onSuccess: (_r, block) => {
      showToast(`${block} refreshed from broker`, "ok");
      void qc.invalidateQueries({ queryKey: ["v1", "account", block] });
      if (block === "positions") void qc.invalidateQueries({ queryKey: ["v1", "account", "positions"] });
    },
    onError: (e) => showToast(formatError(e), "err"),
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

  const list: AccountListResp | undefined = listQ.data;
  const rows = list?.items ?? [];
  const funds = fundsQ.data?.funds ?? {};
  const recon = list?.reconciliation;

  const renderTable = () => {
    if (listQ.isPending) return <div className="mono muted">LOADING…</div>;
    if (listQ.isError) {
      if (listQ.error instanceof ApiClientError && listQ.error.errorCode === "PRECONDITION_FAILED") {
        return <PreconditionNotice err={listQ.error} syncPending={syncAll.isPending} onSync={() => syncAll.mutate()} />;
      }
      return <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />;
    }
    if (rows.length === 0) return <div className="mono muted">NO {tab.toUpperCase()}.</div>;
    const cols = Object.keys(rows[0]).slice(0, 10);
    return (
      <div className="table-wrap" style={{ maxHeight: 420, overflowY: "auto" }}>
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
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {/* funds strip */}
      <div className="panel">
        <div className="panel-head">
          <span>ACCOUNT OVERVIEW</span>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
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
        <div className="panel-body" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {fundsQ.isPending && <div className="mono muted">LOADING…</div>}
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

      {/* tabs */}
      <div className="panel">
        <div className="panel-head">
          <div className="tab-bar" style={{ display: "flex", gap: 4 }}>
            {TABS.map((t) => (
              <button
                key={t}
                className={`tab-btn ${tab === t ? "active" : ""}`}
                onClick={() => setTab(t)}
              >
                {t.toUpperCase()}
              </button>
            ))}
          </div>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span className={`mono ${ageClass(list?.synced_at)}`} style={{ fontSize: "var(--fs-micro)" }}>
              synced {fmtSynced(list?.synced_at)}
            </span>
            <button
              className="btn btn-xs"
              disabled={refreshBlock.isPending}
              onClick={() => refreshBlock.mutate(tab)}
              title="Pull this block from the broker now"
            >
              <RefreshCw size={11} />
            </button>
            <button className="btn btn-xs" disabled={rows.length === 0} onClick={() => downloadCsv(`${tab}.csv`, rows)}>
              CSV
            </button>
          </div>
        </div>

        {/* reconciliation banner (positions tab) */}
        {tab === "positions" && recon && (
          <div
            style={{
              padding: "6px 10px",
              borderBottom: "1px solid var(--border)",
              background: recon.status === "mismatch" ? "rgba(255,61,87,0.12)" : "transparent",
            }}
          >
            <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
              <span className={`badge ${recon.status === "match" ? "badge-pos" : recon.status === "mismatch" ? "badge-neg" : "badge"}`}>
                {recon.status === "match" ? "RECONCILED · MATCH" : recon.status === "mismatch" ? "⚠ RECONCILIATION MISMATCH" : "NO LOCAL DEPLOYMENTS"}
              </span>
              <span className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
                local {recon.local_count} · broker {recon.broker_count} · {recon.checked_at}
              </span>
            </div>
            {recon.status === "mismatch" && (
              <div className="table-wrap" style={{ marginTop: 6 }}>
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
    </div>
  );
}
