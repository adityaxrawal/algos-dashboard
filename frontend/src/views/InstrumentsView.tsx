import { HCell, HGrid } from "../components/ui";
import { DataTable } from "../components/ui/DataTable";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Plus, Trash2 } from "lucide-react";
import { formatError } from "../api/errors";
import { v1, type InstrumentV1 } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { Loading } from "../components/ui/States";
import { useSyncInstrumentsMutation } from "../hooks/useSyncInstrumentsMutation";

/**
 * Instruments & watchlists (DASHBOARD_SPEC page 3): master sync, symbol/name
 * search with segment/type filters, watchlists CRUD with add/remove.
 */

const SEGMENTS = ["", "NSE_EQ", "NSE_FNO", "IDX_I"];
const TYPES = ["", "EQUITY", "FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"];

type WatchlistDetail = Awaited<ReturnType<typeof v1.getWatchlist>>;

function WatchlistRow({
  w,
  active,
  onSelect,
  onDelete,
}: {
  w: { watchlist_id: string; name: string; item_count: number };
  active: boolean;
  onSelect: () => void;
  onDelete: () => void;
}) {
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      onSelect();
    }
  };
  return (
    <div
      role="button"
      tabIndex={0}
      style={{
        display: "flex", gap: 8, alignItems: "center", padding: "5px 8px",
        border: active ? "1px solid var(--amber)" : "1px solid var(--border)",
        cursor: "pointer",
      }}
      onClick={onSelect}
      onKeyDown={onKeyDown}
    >
      <span className="amber mono">{w.name}</span>
      <span className="mono muted fs-micro">{w.item_count} items</span>
      <span className="u-flex-1" />
      <button className="btn btn-xs btn-neg" title="Delete" onClick={(e) => { e.stopPropagation(); onDelete(); }}>
        <Trash2 size={11} />
      </button>
    </div>
  );
}

function WatchlistRenameInput({
  active,
  onRename,
}: {
  active: WatchlistDetail | undefined;
  onRename: (wid: string, name: string) => void;
}) {
  if (!active) return null;
  return (
    <input
      className="input u-w-140px"
      defaultValue={active.name}
      key={active.updated_at}
      onBlur={(e) => {
        const v = e.target.value.trim();
        if (v && v !== active.name) onRename(active.watchlist_id, v);
      }}
      title="Rename on blur"
    />
  );
}

type WatchlistItem = WatchlistDetail["items"][number];

const orDash = (v: string | null | undefined) => v || "—";

function watchlistItemCells(item: WatchlistItem) {
  return {
    symCls: item.in_master ? "amber" : "neg",
    symText: item.symbol ?? item.instrument_id,
    segText: orDash(item.segment),
    typeText: orDash(item.instrument_type),
    secText: orDash(item.security_id),
  };
}

function WatchlistItemRow({
  item,
  idx,
  onRemove,
}: {
  item: WatchlistItem;
  idx: number;
  onRemove: (instrumentId: string) => void;
}) {
  const c = watchlistItemCells(item);
  return (
    <tr>
      <td className="muted">{idx + 1}</td>
      <td className={c.symCls}>{c.symText}</td>
      <td className="cyan">{c.segText}</td>
      <td>{c.typeText}</td>
      <td className="mono muted">{c.secText}</td>
      <td>
        <button className="btn btn-xs" title="Remove" onClick={() => onRemove(item.instrument_id)}>✕</button>
      </td>
    </tr>
  );
}

function WatchlistDetailPanel({
  active,
  onRename,
  onRemoveItem,
}: {
  active: WatchlistDetail | undefined;
  onRename: (wid: string, name: string) => void;
  onRemoveItem: (wid: string, ids: string[]) => void;
}) {
  const title = active ? `WATCHLIST · ${active.name}` : "WATCHLIST DETAIL";
  const removeById = (instId: string) => {
    if (!active) return;
    onRemoveItem(active.watchlist_id, active.items.filter((x) => x.instrument_id !== instId).map((x) => x.instrument_id));
  };
  return (
    <HCell span={12}>
      <div className="panel">
        <div className="panel-head">
          <span>{title}</span>
          <WatchlistRenameInput active={active} onRename={onRename} />
        </div>
        <div className="panel-body u-maxh-300px u-ovy-auto">
          {!active && <div className="mono muted">SELECT A WATCHLIST ON THE LEFT.</div>}
          <DataTable
            wrapClassName="table-wrap"
            items={active?.items}
            emptyText="EMPTY — add instruments from search results with the ＋ WL button."
            headers={["#", "SYMBOL", "SEGMENT", "TYPE", "SEC ID", ""]}
            renderRow={(item, idx) => <WatchlistItemRow key={item.instrument_id} item={item} idx={idx} onRemove={removeById} />}
          />
        </div>
      </div>
    </HCell>
  );
}

function useWatchlistMutations(
  activeWl: string,
  setActiveWl: (id: string) => void,
  setNewName: (v: string) => void,
  refetchDetail: () => Promise<unknown>,
) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const toastErr = (e: unknown) => showToast(formatError(e), "err");
  const refresh = () => { void qc.invalidateQueries({ queryKey: ["v1", "watchlists"] }); void refetchDetail(); };

  const createM = useMutation({
    mutationFn: (name: string) => v1.createWatchlist(name),
    onSuccess: (w) => { showToast(`Created ${w.name}`, "ok"); setNewName(""); void qc.invalidateQueries({ queryKey: ["v1", "watchlists"] }); setActiveWl(w.watchlist_id); },
    onError: toastErr,
  });
  const addM = useMutation({
    mutationFn: ({ wid, ids }: { wid: string; ids: string[] }) => v1.updateWatchlist(wid, { instrument_ids: ids }),
    onSuccess: () => { showToast("Added to watchlist", "ok"); refresh(); },
    onError: toastErr,
  });
  const removeM = useMutation({
    mutationFn: ({ wid, ids }: { wid: string; ids: string[] }) => v1.updateWatchlist(wid, { instrument_ids: ids }),
    onSuccess: () => { showToast("Removed", "ok"); refresh(); },
    onError: toastErr,
  });
  const renameM = useMutation({
    mutationFn: ({ wid, name }: { wid: string; name: string }) => v1.updateWatchlist(wid, { name }),
    onSuccess: () => { showToast("Renamed", "ok"); refresh(); },
    onError: toastErr,
  });
  const deleteM = useMutation({
    mutationFn: (wid: string) => v1.deleteWatchlist(wid),
    onSuccess: () => { showToast("Watchlist deleted", "ok"); if (activeWl) setActiveWl(""); void qc.invalidateQueries({ queryKey: ["v1", "watchlists"] }); },
    onError: toastErr,
  });
  return { createM, addM, removeM, renameM, deleteM };
}

function InstrumentSearchRow({ it, onAdd }: { it: InstrumentV1; onAdd: (it: InstrumentV1) => void }) {
  return (
    <tr>
      <td className="amber">{it.symbol}</td>
      <td className="cyan">{it.segment}</td>
      <td>{it.instrument_type}</td>
      <td className="mono muted">{it.security_id || "—"}</td>
      <td className="r">{it.lot_size ?? "—"}</td>
      <td className="mono">{it.expiry || "—"}</td>
      <td className="muted">{it.kind}</td>
      <td><button className="btn btn-xs" title="Add to active watchlist" onClick={() => onAdd(it)}><Plus size={11} /> WL</button></td>
    </tr>
  );
}

function SearchFilterControls({
  segment, setSegment, itype, setItype, syncPending, onSync,
}: {
  segment: string; setSegment: (v: string) => void;
  itype: string; setItype: (v: string) => void;
  syncPending: boolean; onSync: () => void;
}) {
  return (
    <div className="row">
      <select className="select" value={segment} onChange={(e) => setSegment(e.target.value)}>
        {SEGMENTS.map((s) => <option key={s} value={s}>{s || "ALL SEGMENTS"}</option>)}
      </select>
      <select className="select" value={itype} onChange={(e) => setItype(e.target.value)}>
        {TYPES.map((t) => <option key={t} value={t}>{t || "ALL TYPES"}</option>)}
      </select>
      <button className="btn btn-xs" disabled={syncPending} onClick={onSync}><Download size={11} /> SYNC MASTER</button>
    </div>
  );
}

function useInstrumentSearch(q: string, segment: string, itype: string) {
  return useQuery({
    queryKey: ["v1", "instruments", q, segment, itype],
    queryFn: () => v1.instruments({ q, segment: segment || undefined, instrument_type: itype || undefined, limit: 50 }),
    enabled: q.trim().length >= 1 || segment !== "" || itype !== "",
  });
}

function InstrumentSearchPanel({ onAdd }: { onAdd: (inst: InstrumentV1) => void }) {
  const [q, setQ] = useState("");
  const [segment, setSegment] = useState("");
  const [itype, setItype] = useState("");
  const searchQ = useInstrumentSearch(q, segment, itype);
  const syncM = useSyncInstrumentsMutation("Master sync queued");
  const countLabel = searchQ.data ? `${searchQ.data.items.length} results` : "";

  return (
    <HCell span={8}>
      <div className="panel">
        <div className="panel-head">
          <span>INSTRUMENT SEARCH</span>
          <SearchFilterControls segment={segment} setSegment={setSegment} itype={itype} setItype={setItype} syncPending={syncM.isPending} onSync={() => syncM.mutate()} />
        </div>
        <div className="panel-body">
          <div className="u-d-flex u-gap-6px u-mb-8px">
            <label className="u-d-flex u-gap-6px u-ai-center u-flex-1"><span className="muted mono fs-micro">SEARCH</span>
              <input className="input u-flex-1" placeholder="symbol or name…" value={q} onChange={(e) => setQ(e.target.value.toUpperCase())} /></label>
            <span className="mono muted u-fs-micro u-as-center">{countLabel}</span>
          </div>
          <DataTable
            query={searchQ}
            wrapClassName="table-wrap u-maxh-300px u-ovy-auto"
            items={searchQ.data?.items}
            emptyText="NO MATCHES — try SYNC MASTER (cached CSVs work offline too)."
            headers={["SYMBOL", "SEGMENT", "TYPE", "SEC ID", "LOT", "EXPIRY", "KIND", ""]}
            renderRow={(it) => <InstrumentSearchRow key={it.instrument_id} it={it} onAdd={onAdd} />}
          />
        </div>
      </div>
    </HCell>
  );
}

function WatchlistsItems({
  items,
  activeWl,
  onSelect,
  onDelete,
}: {
  items: { watchlist_id: string; name: string; item_count: number }[];
  activeWl: string;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  if (items.length === 0) return <div className="mono muted">NO WATCHLISTS YET.</div>;
  return (
    <>
      {items.map((w) => (
        <WatchlistRow key={w.watchlist_id} w={w} active={activeWl === w.watchlist_id} onSelect={() => onSelect(w.watchlist_id)} onDelete={() => onDelete(w.watchlist_id)} />
      ))}
    </>
  );
}

function WatchlistsBody({
  wlQ,
  activeWl,
  onSelect,
  onDelete,
}: {
  wlQ: { isPending: boolean; isError: boolean; error: unknown; data?: { items: { watchlist_id: string; name: string; item_count: number }[] }; refetch: () => Promise<unknown> };
  activeWl: string;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  if (wlQ.isPending) return <Loading />;
  if (wlQ.isError) return <ErrorCard err={wlQ.error} onRetry={() => void wlQ.refetch()} />;
  if (!wlQ.data) return null;
  return <WatchlistsItems items={wlQ.data.items} activeWl={activeWl} onSelect={onSelect} onDelete={onDelete} />;
}

function WatchlistsPanel({
  newName,
  setNewName,
  createBusy,
  onCreate,
  wlQ,
  activeWl,
  onSelect,
  onDelete,
}: {
  newName: string;
  setNewName: (v: string) => void;
  createBusy: boolean;
  onCreate: (name: string) => void;
  wlQ: Parameters<typeof WatchlistsBody>[0]["wlQ"];
  activeWl: string;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  const createDisabled = createBusy || !newName.trim();
  return (
    <HCell span={4}>
      <div className="panel">
        <div className="panel-head"><span>WATCHLISTS</span></div>
        <div className="panel-body u-d-flex u-fd-column u-gap-8px">
          <div className="u-d-flex u-gap-6px">
            <label className="u-d-flex u-gap-6px u-ai-center u-flex-1"><span className="muted mono fs-micro">NAME</span>
              <input className="input u-flex-1" placeholder="new watchlist name…" value={newName} onChange={(e) => setNewName(e.target.value)} /></label>
            <button className="btn btn-amber" disabled={createDisabled} onClick={() => onCreate(newName.trim())}>CREATE</button>
          </div>
          <WatchlistsBody wlQ={wlQ} activeWl={activeWl} onSelect={onSelect} onDelete={onDelete} />
        </div>
      </div>
    </HCell>
  );
}

export function InstrumentsView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const [newName, setNewName] = useState("");
  const [activeWl, setActiveWl] = useState<string>("");

  const wlQ = useQuery({ queryKey: ["v1", "watchlists"], queryFn: v1.watchlists });
  const wlDetailQ = useQuery({
    queryKey: ["v1", "watchlist", activeWl],
    queryFn: () => v1.getWatchlist(activeWl),
    enabled: activeWl !== "",
  });

  const { createM, addM, removeM, renameM, deleteM } = useWatchlistMutations(activeWl, setActiveWl, setNewName, () => wlDetailQ.refetch());

  const addToWatchlist = (inst: InstrumentV1) => {
    if (!activeWl) { showToast("Select a watchlist first (create one below)", "err"); return; }
    const current = wlDetailQ.data?.items.map((i) => i.instrument_id) ?? [];
    if (current.includes(inst.instrument_id)) { showToast(`${inst.symbol} already in list`, "info"); return; }
    addM.mutate({ wid: activeWl, ids: [...current, inst.instrument_id] });
  };

  return (
    <HGrid>
      <InstrumentSearchPanel onAdd={addToWatchlist} />
      <WatchlistsPanel
        newName={newName} setNewName={setNewName} createBusy={createM.isPending}
        onCreate={(name) => createM.mutate(name)} wlQ={wlQ} activeWl={activeWl}
        onSelect={setActiveWl} onDelete={(wid) => deleteM.mutate(wid)}
      />
      <WatchlistDetailPanel
        active={wlDetailQ.data}
        onRename={(wid, name) => renameM.mutate({ wid, name })}
        onRemoveItem={(wid, ids) => removeM.mutate({ wid, ids })}
      />
    </HGrid>
  );
}
