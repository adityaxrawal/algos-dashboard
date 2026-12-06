import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { v1, type DeploymentV1 } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { depKeys } from "../hooks/depKeys";
import { useTerminalStore } from "../store/terminalStore";
import { sumDec } from "../utils/decimal";
import { fmtDec } from "../utils/decimalFormat";
import { CreateDeployment } from "./fleet/CreateDeployment";
import { DeploymentCard as Card } from "./fleet/DeploymentCard";
import { DeploymentDetail } from "./fleet/DeploymentDetail";
import { HCell, HGrid } from "../components/ui";
import { Loading } from "../components/ui/States";

/**
 * Deployments (F1) — DASHBOARD_SPEC §7/§8 on DEP-01..11 + RT-01: paper, and live behind the typed pre-flight gate.
 */

function isFnoDeployment(d: DeploymentV1): boolean {
  const fnoEnabled = Boolean((d as unknown as { fno?: { enabled?: boolean } }).fno?.enabled);
  return fnoEnabled || d.instrument_ids.some((i) => i.startsWith("NSE_FNO:") || i.startsWith("MCX_FO:"));
}

function isBreakerBlocked(d: DeploymentV1, trippedScopes: Set<string>): boolean {
  return trippedScopes.has("account") || trippedScopes.has(isFnoDeployment(d) ? "fno" : "equity");
}

function KillSwitchBanner({ ks }: { ks: { engaged?: boolean; since?: string | null; reason?: string | null } | undefined }) {
  if (!ks?.engaged) return null;
  return (
    <div className="panel"><div className="panel-body mono neg fs-chrome">
      KILL SWITCH ENGAGED since {ks.since} — {ks.reason}. Start/resume is blocked until it is released (F5).
    </div></div>
  );
}

function reconBannerMessage(recon: { status: string; stale?: boolean; diffs: unknown[] }) {
  const staleTag = recon.stale ? " (STALE)" : "";
  return `RECONCILIATION ${recon.status.toUpperCase()}${staleTag} — broker vs local differ (${recon.diffs.length} position diff(s)). Resolve or acknowledge on F9 BROKER.`;
}

function ReconBanner({ hasLive, recon }: { hasLive: boolean; recon: { status: string; stale?: boolean; diffs: unknown[] } | undefined }) {
  if (!hasLive || !recon) return null;
  if (recon.status === "match") return null;
  return (
    <div className="panel"><div className="panel-body mono neg fs-chrome">
      {reconBannerMessage(recon)}
    </div></div>
  );
}

function FleetBanners({
  ks,
  hasLive,
  recon,
}: {
  ks: { engaged?: boolean; since?: string | null; reason?: string | null } | undefined;
  hasLive: boolean;
  recon: { status: string; stale?: boolean; diffs: unknown[] } | undefined;
}) {
  return (
    <>
      <KillSwitchBanner ks={ks} />
      <ReconBanner hasLive={hasLive} recon={recon} />
    </>
  );
}

function useFleetDeepLinks(setShowCreate: (v: boolean) => void, setSelectedId: (id: string) => void) {
  const focusId = useTerminalStore((s) => s.focusDeploymentId);
  const clearFocus = useTerminalStore((s) => s.clearFocusDeployment);
  const deployDraft = useTerminalStore((s) => s.deployDraft);
  useEffect(() => {
    if (deployDraft) setShowCreate(true);
  }, [deployDraft, setShowCreate]);
  useEffect(() => {
    if (!focusId) return;
    setSelectedId(focusId); // deep link from Monitor
    clearFocus();
  }, [focusId, clearFocus, setSelectedId]);
}

function FleetKpiStrip({ running, total, capital, killEngaged }: { running: number; total: number; capital: string; killEngaged: boolean }) {
  return (
    <div className="kpi-strip">
      <div className="kpi-box"><div className="kpi-label">RUNNING</div><div className="kpi-val">{running}/{total}</div></div>
      <div className="kpi-box"><div className="kpi-label">ACTIVE CAPITAL ₹</div><div className="kpi-val">{fmtDec(capital, { dp: 0 })}</div></div>
      <div className="kpi-box"><div className="kpi-label">KILL SWITCH</div><div className={`kpi-val ${killEngaged ? "neg" : "pos"}`}>{killEngaged ? "ENGAGED" : "OFF"}</div></div>
    </div>
  );
}

function FleetListStatus({
  listQ,
  count,
}: {
  listQ: { isPending: boolean; isError: boolean; isSuccess: boolean; error: unknown; refetch: () => Promise<unknown> };
  count: number;
}) {
  if (listQ.isPending) return <Loading />;
  if (listQ.isError) return <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />;
  if (count > 0) return null;
  return <div className="mono muted fs-chrome">No deployments yet — create one with “+ NEW”.</div>;
}

function LoadMoreButton({ nextCursor, onLoadMore }: { nextCursor: string | null; onLoadMore: () => void }) {
  if (!nextCursor) return null;
  return <button type="button" className="btn btn-xs" onClick={onLoadMore}>LOAD MORE DEPLOYMENTS</button>;
}

function FleetListPanel({
  items,
  selectedId,
  setSelectedId,
  showCreate,
  setShowCreate,
  hasLive,
  killEngaged,
  trippedScopes,
  listQ,
  nextCursor,
  onLoadMore,
}: {
  items: DeploymentV1[];
  selectedId: string | null;
  setSelectedId: (id: string) => void;
  showCreate: boolean;
  setShowCreate: React.Dispatch<React.SetStateAction<boolean>>;
  hasLive: boolean;
  killEngaged: boolean;
  trippedScopes: Set<string>;
  listQ: { isPending: boolean; isError: boolean; isSuccess: boolean; error: unknown; refetch: () => Promise<unknown> };
  nextCursor: string | null;
  onLoadMore: () => void;
}) {
  const running = items.filter((d) => d.state === "running").length;
  const capital = sumDec(items.filter((d) => ["running", "paused", "pausing"].includes(d.state)).map((d) => d.capital));
  const titleSuffix = hasLive ? " — LIVE ACTIVE" : " (PAPER)";
  const btnLabel = showCreate ? "CLOSE" : "+ NEW";
  return (
    <div className="panel" style={hasLive ? { borderColor: "var(--neg)" } : undefined}>
      <div className="panel-head">
        <span>DEPLOYMENTS{titleSuffix}</span>
        <button className="btn btn-xs btn-amber" onClick={() => setShowCreate((v) => !v)}>{btnLabel}</button>
      </div>
      <div className="panel-body stack">
        <FleetKpiStrip running={running} total={items.length} capital={capital} killEngaged={killEngaged} />
        <FleetListStatus listQ={listQ} count={items.length} />
        <div className="u-d-grid u-gtc-repeat-auto-fill-minmax-280px-1fr u-gap-8px">
          {items.map((d) => (
            <Card key={d.deployment_id} d={d} selected={d.deployment_id === selectedId} breakerBlocked={isBreakerBlocked(d, trippedScopes)} onSelect={() => setSelectedId(d.deployment_id)} />
          ))}
        </div>
        <LoadMoreButton nextCursor={nextCursor} onLoadMore={onLoadMore} />
      </div>
    </div>
  );
}

function useDeploymentsList() {
  const listQ = useQuery({ queryKey: depKeys.list, queryFn: () => v1.deployments({ limit: 100 }), refetchInterval: 10_000 });
  const [extraDeps, setExtraDeps] = useState<DeploymentV1[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  useEffect(() => {
    setExtraDeps([]);
    setNextCursor(listQ.data?.has_more ? listQ.data.next_cursor : null);
  }, [listQ.data]);
  const items = [...(listQ.data?.items ?? []), ...extraDeps];
  const loadMore = async () => {
    if (!nextCursor) return;
    const p = await v1.deployments({ limit: 100, cursor: nextCursor });
    setExtraDeps((prev) => [...prev, ...p.items]);
    setNextCursor(p.has_more ? p.next_cursor : null);
  };
  return { listQ, items, nextCursor, loadMore };
}

function useFleetRiskData(hasLive: boolean) {
  const riskQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const breakersQ = useQuery({ queryKey: ["v1", "risk", "breakers"], queryFn: v1.riskBreakers, refetchInterval: 15_000, staleTime: 10_000 });
  const reconQ = useQuery({ queryKey: ["v1", "reconciliation"], queryFn: v1.reconciliation, enabled: hasLive, refetchInterval: 15_000 });
  const trippedScopes = new Set((breakersQ.data?.items ?? []).filter((b) => b.tripped).map((b) => b.scope));
  const ks = riskQ.data?.kill_switch;
  return { trippedScopes, ks, recon: reconQ.data };
}

function CreateDeploymentCell({ show, onCreated }: { show: boolean; onCreated: (id: string) => void }) {
  if (!show) return null;
  return <HCell span={5}><CreateDeployment onCreated={onCreated} /></HCell>;
}

function SelectedDeploymentDetail({ dep }: { dep: DeploymentV1 | null }) {
  if (!dep) return null;
  return <DeploymentDetail dep={dep} />;
}

export function FleetView() {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  useFleetDeepLinks(setShowCreate, setSelectedId);

  const { listQ, items, nextCursor, loadMore } = useDeploymentsList();
  const hasLive = items.some((d) => d.mode === "live");
  const { trippedScopes, ks, recon } = useFleetRiskData(hasLive);
  const selected = items.find((d) => d.deployment_id === selectedId) ?? null;

  return (
    <div className="stack">
      <FleetBanners ks={ks} hasLive={hasLive} recon={recon} />
      <HGrid>
        <HCell span={showCreate ? 7 : 12}>
          <FleetListPanel
            items={items}
            selectedId={selectedId}
            setSelectedId={setSelectedId}
            showCreate={showCreate}
            setShowCreate={setShowCreate}
            hasLive={hasLive}
            killEngaged={Boolean(ks?.engaged)}
            trippedScopes={trippedScopes}
            listQ={listQ}
            nextCursor={nextCursor}
            onLoadMore={() => void loadMore()}
          />
        </HCell>
        <CreateDeploymentCell show={showCreate} onCreated={(id) => { setSelectedId(id); setShowCreate(false); }} />
      </HGrid>
      <SelectedDeploymentDetail dep={selected} />
    </div>
  );
}
