import { useQuery, useQueryClient } from "@tanstack/react-query";
import { v1, type OrderRow } from "../api/v1";
import { depKeys } from "../hooks/depKeys";
import { useUrlState } from "../hooks/useUrlState";
import { Headroom } from "./blotter/Headroom";
import { DrawdownBreakersPanel } from "./blotter/DrawdownBreakersPanel";
import { OrderDrawer } from "./blotter/OrderDrawer";
import { GlobalLimitsPanel, KillSwitchPanel, RiskEventsPanel } from "./blotter/RiskPanels";
import { HCell, HGrid } from "../components/ui";
import { DataTable } from "../components/ui/DataTable";
import { OrderCoreCells } from "./shared/OrderCells";

/**
 * Blotter & Risk (F5) — DASHBOARD_SPEC §9/§10 on ORD-01..03, RSK-01..05.
 * Filters live in the URL (shareable); engage/release are typed-confirmation flows.
 */

function csv(rows: Record<string, unknown>[]): string {
  if (rows.length === 0) return "";
  const cols = Object.keys(rows[0]);
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  return [cols.join(","), ...rows.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n");
}
function download(name: string, text: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

function BlotterFilters({
  mode, setMode, status, setStatus, symbol, setSymbol, from, setFrom, to, setTo, rows,
}: {
  mode: string; setMode: (v: string) => void;
  status: string; setStatus: (v: string) => void;
  symbol: string; setSymbol: (v: string) => void;
  from: string; setFrom: (v: string) => void;
  to: string; setTo: (v: string) => void;
  rows: OrderRow[];
}) {
  return (
    <div className="u-d-flex u-gap-6px u-fw-wrap">
      <select className="select" aria-label="mode" value={mode} onChange={(e) => setMode(e.target.value)}>
        <option value="">ALL MODES</option><option value="paper">PAPER</option><option value="live">LIVE</option>
      </select>
      <select className="select" aria-label="status" value={status} onChange={(e) => setStatus(e.target.value)}>
        <option value="">ANY STATE</option>
        {["submitted", "filled", "rejected", "cancelled"].map((s) => <option key={s} value={s}>{s.toUpperCase()}</option>)}
      </select>
      <input className="input u-w-90px" aria-label="symbol" placeholder="SYMBOL" value={symbol} onChange={(e) => setSymbol(e.target.value)} />
      <input className="input" aria-label="from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
      <input className="input" aria-label="to" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
      <button className="btn btn-xs" disabled={rows.length === 0} onClick={() => download("orders.csv", csv(rows as unknown as Record<string, unknown>[]))}>EXPORT CSV</button>
    </div>
  );
}

function modeBadgeProps(mode: string | null | undefined) {
  return {
    modeCls: mode === "live" ? "badge-neg" : "badge-muted",
    modeText: (mode ?? "?").toUpperCase(),
  };
}

function BlotterOrderRow({ o, selected, onSelect }: { o: OrderRow; selected: boolean; onSelect: () => void }) {
  const { modeCls, modeText } = modeBadgeProps(o.mode);
  return (
    <tr className={selected ? "active" : ""} style={{ cursor: "pointer" }} onClick={onSelect}>
      <td className="mono muted">{o.created_at.slice(0, 19).replace("T", " ")}</td>
      <td><span className={`badge ${modeCls}`}>{modeText}</span></td>
      <td className="mono muted">{o.deployment_id}</td>
      <OrderCoreCells symbol={o.symbol} side={o.side} filledQty={o.filled_qty} qty={o.qty} state={o.state} />
      <td className="mono muted">{o.reject_reason ?? ""}</td>
    </tr>
  );
}

function isRangeOverOneYear(from: string, to: string) {
  if (!from || !to) return false;
  return (new Date(to).getTime() - new Date(from).getTime()) / 86_400_000 > 366;
}

function BlotterOrderDrawer({ selected, onClose }: { selected: string; onClose: () => void }) {
  if (!selected) return null;
  return <OrderDrawer orderId={selected} onClose={onClose} />;
}

function useBlotterOrders(mode: string, status: string, symbol: string, from: string, to: string) {
  const q = useQuery({
    queryKey: ["v1", "orders", mode, status, symbol, from, to],
    queryFn: () => v1.orders({ mode, status, symbol: symbol.toUpperCase() || undefined, from, to, limit: 100 }),
    refetchInterval: 15_000,
  });
  return { q, rows: q.data?.items ?? [] };
}

function Blotter() {
  const [mode, setMode] = useUrlState("mode");
  const [status, setStatus] = useUrlState("status");
  const [symbol, setSymbol] = useUrlState("symbol");
  const [from, setFrom] = useUrlState("from");
  const [to, setTo] = useUrlState("to");
  const [selected, setSelected] = useUrlState("order");
  const { q, rows } = useBlotterOrders(mode, status, symbol, from, to);
  return (
    <>
      <div className="panel">
        <div className="panel-head">
          <span>BLOTTER</span>
          <BlotterFilters
            mode={mode} setMode={setMode} status={status} setStatus={setStatus}
            symbol={symbol} setSymbol={setSymbol} from={from} setFrom={setFrom} to={to} setTo={setTo} rows={rows}
          />
        </div>
        <div className="panel-body u-ov-auto u-maxh-340px">
          {isRangeOverOneYear(from, to) && <div className="mono neg">Date range must be ≤ 1 year.</div>}
          <DataTable
            query={q}
            showLoading
            items={q.isSuccess ? rows : undefined}
            emptyText="NO ORDERS MATCH THE FILTERS."
            headers={["TIME", "MODE", "DEPLOYMENT", "SYMBOL", "SIDE", "QTY", "STATE", "REASON"]}
            renderRow={(o) => <BlotterOrderRow key={o.order_id} o={o} selected={selected === o.order_id} onSelect={() => setSelected(o.order_id)} />}
          />
        </div>
      </div>
      <BlotterOrderDrawer selected={selected} onClose={() => setSelected("")} />
    </>
  );
}

export function BlotterRiskView() {
  const qc = useQueryClient();
  const limitsQ = useQuery({ queryKey: depKeys.risk, queryFn: v1.riskLimits, refetchInterval: 15_000 });
  const refresh = () => { void qc.invalidateQueries({ queryKey: depKeys.risk }); void qc.invalidateQueries({ queryKey: depKeys.list }); };

  return (
    <HGrid>
      <HCell span={12}><DrawdownBreakersPanel /></HCell>
      <HCell span={12}><Headroom /></HCell>
      <HCell span={8}><Blotter /></HCell>
      <RiskEventsPanel />
      <KillSwitchPanel limitsQ={limitsQ} onRefresh={refresh} />
      <GlobalLimitsPanel limitsQ={limitsQ} onRefresh={refresh} />
    </HGrid>
  );
}
