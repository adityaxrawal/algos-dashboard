import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, RefreshCw } from "lucide-react";
import { ApiClientError, formatError } from "../api/errors";
import { v1, type AccountListResp } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { downloadCsv } from "../utils/csv";
import { HCell, HGrid } from "../components/ui";
import { DataTable } from "../components/ui/DataTable";
import { Loading } from "../components/ui/States";

/**
 * Account overview (DASHBOARD_SPEC page 2): broker is the source of truth;
 * each block shows its own last-synced time + refresh; positions carry the
 * local-vs-broker reconciliation banner.
 */

type Tab = "holdings" | "positions" | "orders" | "trades";

function formatAgeShort(ageS: number): string {
  if (ageS < 60) return `${ageS}s`;
  return ageS < 3600 ? `${Math.round(ageS / 60)}m` : `${Math.round(ageS / 3600)}h`;
}

function fmtSynced(iso: string | null | undefined): string {
  if (!iso) return "never";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const ageS = Math.max(0, Math.round((Date.now() - t) / 1000));
  return `${iso} (${formatAgeShort(ageS)} ago)`;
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

function formatCellVal(v: unknown): string {
  if (v === null || v === undefined) return "—";
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

function AccountRowsTable({ rows, block }: { rows: Record<string, unknown>[]; block: Tab }) {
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
                <td key={c} className={typeof r[c] === "number" ? "r mono" : "mono"}>{formatCellVal(r[c])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const RECON_BADGE: Record<string, [string, string]> = {
  match: ["badge-pos", "RECONCILED · MATCH"],
  mismatch: ["badge-neg", "⚠ RECONCILIATION MISMATCH"],
};

function PositionsReconBanner({ recon }: { recon: NonNullable<AccountListResp["reconciliation"]> }) {
  const [badgeCls, badgeLabel] = RECON_BADGE[recon.status] ?? ["badge", "NO LOCAL DEPLOYMENTS"];
  return (
    <div className={`u-p-6px-10px u-bb-1px-solid-border${recon.status === "mismatch" ? " recon-mismatch" : ""}`}>
      <div className="u-d-flex u-gap-10px u-ai-center u-fw-wrap">
        <span className={`badge ${badgeCls}`}>{badgeLabel}</span>
        <span className="mono muted fs-micro">local {recon.local_count} · broker {recon.broker_count} · {recon.checked_at}</span>
      </div>
      {recon.status === "mismatch" && (
        <DataTable
          wrapClassName="table-wrap u-mt-6px"
          items={recon.diffs}
          headers={["SYMBOL", "SEC ID", "LOCAL", "BROKER", "Δ"]}
          renderRow={(d) => (
            <tr key={`${d.symbol}-${d.security_id}`}>
              <td className="amber">{d.symbol}</td>
              <td className="mono muted">{d.security_id || "—"}</td>
              <td className="r mono">{d.local_qty}</td>
              <td className="r mono">{d.broker_qty}</td>
              <td className="r mono neg">{d.delta}</td>
            </tr>
          )}
        />
      )}
    </div>
  );
}

function isPreconditionErr(err: unknown): err is ApiClientError {
  return err instanceof ApiClientError && err.errorCode === "PRECONDITION_FAILED";
}

function BlockErrorView({
  error,
  sync,
  onRetry,
}: {
  error: unknown;
  sync: { isPending: boolean; mutate: () => void };
  onRetry: () => void;
}) {
  if (isPreconditionErr(error)) {
    return <PreconditionNotice err={error} syncPending={sync.isPending} onSync={() => sync.mutate()} />;
  }
  return <ErrorCard err={error} onRetry={onRetry} />;
}

function AccountBlockBody({
  listQ,
  block,
  rows,
  syncAll,
}: {
  listQ: { isPending: boolean; isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  block: Tab;
  rows: Record<string, unknown>[];
  syncAll: { isPending: boolean; mutate: () => void };
}) {
  if (listQ.isPending) return <Loading />;
  if (listQ.isError) return <BlockErrorView error={listQ.error} sync={syncAll} onRetry={() => void listQ.refetch()} />;
  return <AccountRowsTable rows={rows} block={block} />;
}

function AccountBlockHeader({
  block,
  syncedAt,
  refreshBusy,
  rows,
  onRefresh,
}: {
  block: Tab;
  syncedAt: string | null | undefined;
  refreshBusy: boolean;
  rows: Record<string, unknown>[];
  onRefresh: () => void;
}) {
  return (
    <div className="panel-head">
      <span>{block.toUpperCase()}</span>
      <div className="row">
        <span className={`mono fs-micro ${ageClass(syncedAt)}`}>synced {fmtSynced(syncedAt)}</span>
        <button className="btn btn-xs" disabled={refreshBusy} onClick={onRefresh} title="Pull this block from the broker now">
          <RefreshCw size={11} />
        </button>
        <button className="btn btn-xs" disabled={rows.length === 0} onClick={() => downloadCsv(`${block}.csv`, rows)}>CSV</button>
      </div>
    </div>
  );
}

function BlockReconSlot({ block, recon }: { block: Tab; recon: AccountListResp["reconciliation"] }) {
  if (block !== "positions" || !recon) return null;
  return <PositionsReconBanner recon={recon} />;
}

function useAccountBlockQueries(block: Tab) {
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
  return { listQ, refreshBlock };
}

function accountListParts(list: AccountListResp | undefined) {
  if (!list) return { rows: [] as Record<string, unknown>[], syncedAt: undefined, recon: undefined };
  return { rows: list.items, syncedAt: list.synced_at, recon: list.reconciliation };
}

/** One broker block (holdings / positions / orders / trades): its own synced-at, refresh, CSV and (positions) reconciliation banner. */
function AccountBlock({ block, syncAll }: { block: Tab; syncAll: { isPending: boolean; mutate: () => void } }) {
  const { listQ, refreshBlock } = useAccountBlockQueries(block);
  const { rows, syncedAt, recon } = accountListParts(listQ.data);

  return (
    <div className="panel" data-testid={`account-${block}`}>
      <AccountBlockHeader
        block={block} syncedAt={syncedAt} refreshBusy={refreshBlock.isPending}
        rows={rows} onRefresh={() => refreshBlock.mutate()}
      />
      <BlockReconSlot block={block} recon={recon} />
      <div className="panel-body"><AccountBlockBody listQ={listQ} block={block} rows={rows} syncAll={syncAll} /></div>
    </div>
  );
}

const isScalarEntry = ([, v]: [string, unknown]) => typeof v === "number" || typeof v === "string";

function FundsEntriesList({ entries }: { entries: [string, unknown][] }) {
  if (entries.length === 0) return <div className="mono muted">EMPTY FUNDS PAYLOAD.</div>;
  return (
    <>
      {entries.map(([k, v]) => (
        <div className="kpi-box" key={k}>
          <div className="kpi-label">{k.replace(/([A-Z])/g, " $1").toUpperCase()}</div>
          <div className="kpi-val">{typeof v === "number" ? v.toLocaleString("en-IN") : String(v)}</div>
        </div>
      ))}
    </>
  );
}

function FundsPanelBody({
  fundsQ,
  funds,
  sync,
}: {
  fundsQ: { isPending: boolean; isError: boolean; isSuccess: boolean; error: unknown; refetch: () => Promise<unknown> };
  funds: Record<string, unknown>;
  sync: { isPending: boolean; mutate: () => void };
}) {
  if (fundsQ.isPending) return <Loading />;
  if (fundsQ.isError) return <BlockErrorView error={fundsQ.error} sync={sync} onRetry={() => void fundsQ.refetch()} />;
  const entries = Object.entries(funds).filter(isScalarEntry);
  if (!fundsQ.isSuccess) return null;
  return <FundsEntriesList entries={entries} />;
}

function AccountOverviewHeader({
  syncedAt,
  syncPending,
  onRefetch,
  onSyncAll,
}: {
  syncedAt: string | null | undefined;
  syncPending: boolean;
  onRefetch: () => void;
  onSyncAll: () => void;
}) {
  return (
    <div className="panel-head">
      <span>ACCOUNT OVERVIEW</span>
      <div className="row">
        <span className={`mono ${ageClass(syncedAt)}`} style={{ fontSize: "var(--fs-micro)" }}>
          funds synced {fmtSynced(syncedAt)}
        </span>
        <button className="btn btn-xs" onClick={onRefetch}><RefreshCw size={11} /></button>
        <button className="btn btn-xs btn-amber" disabled={syncPending} onClick={onSyncAll}>
          <Download size={11} /> SYNC ALL
        </button>
      </div>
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
  const sync = { isPending: syncAll.isPending, mutate: () => syncAll.mutate() };

  return (
    <HGrid>
      <HCell span={12}>
        <div className="panel">
          <AccountOverviewHeader
            syncedAt={fundsQ.data?.synced_at}
            syncPending={syncAll.isPending}
            onRefetch={() => void fundsQ.refetch()}
            onSyncAll={() => syncAll.mutate()}
          />
          <div className="panel-body u-d-flex u-gap-8px u-fw-wrap">
            <FundsPanelBody fundsQ={fundsQ} funds={fundsQ.data?.funds ?? {}} sync={sync} />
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
