import { HCell, HGrid } from "../components/ui";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Plus, Trash2 } from "lucide-react";
import { formatError } from "../api/client";
import { v1, type InstrumentV1 } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { Loading } from "../components/ui/States";

/**
 * Instruments & watchlists (DASHBOARD_SPEC page 3): master sync, symbol/name
 * search with segment/type filters, watchlists CRUD with add/remove.
 */

const SEGMENTS = ["", "NSE_EQ", "NSE_FNO", "IDX_I"];
const TYPES = ["", "EQUITY", "FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"];

export function InstrumentsView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();

  const [q, setQ] = useState("");
  const [segment, setSegment] = useState("");
  const [itype, setItype] = useState("");
  const [newName, setNewName] = useState("");
  const [activeWl, setActiveWl] = useState<string>("");

  const searchQ = useQuery({
    queryKey: ["v1", "instruments", q, segment, itype],
    queryFn: () => v1.instruments({ q, segment: segment || undefined, instrument_type: itype || undefined, limit: 50 }),
    enabled: q.trim().length >= 1 || segment !== "" || itype !== "",
  });
  const wlQ = useQuery({ queryKey: ["v1", "watchlists"], queryFn: v1.watchlists });
  const wlDetailQ = useQuery({
    queryKey: ["v1", "watchlist", activeWl],
    queryFn: () => v1.getWatchlist(activeWl),
    enabled: activeWl !== "",
  });

  const toastErr = (e: unknown) => showToast(formatError(e), "err");
  const invalidateWl = () => qc.invalidateQueries({ queryKey: ["v1", "watchlists"] });

  const syncM = useMutation({
    mutationFn: () => v1.syncInstruments({ refresh: true }),
    onSuccess: (r) => { showToast(`Master sync queued (${r.job_id})`, "ok"); void qc.invalidateQueries({ queryKey: ["v1", "jobs"] }); },
    onError: toastErr,
  });
  const createM = useMutation({
    mutationFn: (name: string) => v1.createWatchlist(name),
    onSuccess: (w) => { showToast(`Created ${w.name}`, "ok"); setNewName(""); void invalidateWl(); setActiveWl(w.watchlist_id); },
    onError: toastErr,
  });
  const addM = useMutation({
    mutationFn: ({ wid, ids }: { wid: string; ids: string[] }) => v1.updateWatchlist(wid, { instrument_ids: ids }),
    onSuccess: () => { showToast("Added to watchlist", "ok"); void invalidateWl(); void wlDetailQ.refetch(); },
    onError: toastErr,
  });
  const removeM = useMutation({
    mutationFn: ({ wid, ids }: { wid: string; ids: string[] }) => v1.updateWatchlist(wid, { instrument_ids: ids }),
    onSuccess: () => { showToast("Removed", "ok"); void invalidateWl(); void wlDetailQ.refetch(); },
    onError: toastErr,
  });
  const renameM = useMutation({
    mutationFn: ({ wid, name }: { wid: string; name: string }) => v1.updateWatchlist(wid, { name }),
    onSuccess: () => { showToast("Renamed", "ok"); void invalidateWl(); void wlDetailQ.refetch(); },
    onError: toastErr,
  });
  const deleteM = useMutation({
    mutationFn: (wid: string) => v1.deleteWatchlist(wid),
    onSuccess: () => { showToast("Watchlist deleted", "ok"); setActiveWl(""); void invalidateWl(); },
    onError: toastErr,
  });

  const addToWatchlist = (inst: InstrumentV1) => {
    if (!activeWl) {
      showToast("Select a watchlist first (create one below)", "err");
      return;
    }
    const current = wlDetailQ.data?.items.map((i) => i.instrument_id) ?? [];
    if (current.includes(inst.instrument_id)) {
      showToast(`${inst.symbol} already in list`, "info");
      return;
    }
    addM.mutate({ wid: activeWl, ids: [...current, inst.instrument_id] });
  };

  const active = wlDetailQ.data;

  return (
    <HGrid>
      {/* search */}
      <HCell span={8}>
      <div className="panel">
        <div className="panel-head">
          <span>INSTRUMENT SEARCH</span>
          <div className="row">
            <select className="select" value={segment} onChange={(e) => setSegment(e.target.value)}>
              {SEGMENTS.map((s) => <option key={s} value={s}>{s || "ALL SEGMENTS"}</option>)}
            </select>
            <select className="select" value={itype} onChange={(e) => setItype(e.target.value)}>
              {TYPES.map((t) => <option key={t} value={t}>{t || "ALL TYPES"}</option>)}
            </select>
            <button className="btn btn-xs" disabled={syncM.isPending} onClick={() => syncM.mutate()}>
              <Download size={11} /> SYNC MASTER
            </button>
          </div>
        </div>
        <div className="panel-body">
          <div className="u-d-flex u-gap-6px u-mb-8px">
            <input
              className="input u-flex-1"
              placeholder="symbol or name…"
              value={q}
              onChange={(e) => setQ(e.target.value.toUpperCase())}

            />
            <span className="mono muted u-fs-micro u-as-center">
              {searchQ.data ? `${searchQ.data.items.length} results` : ""}
            </span>
          </div>
          {searchQ.isError && <ErrorCard err={searchQ.error} onRetry={() => void searchQ.refetch()} />}
          {searchQ.data && searchQ.data.items.length === 0 && (
            <div className="mono muted">NO MATCHES — try SYNC MASTER (cached CSVs work offline too).</div>
          )}
          {searchQ.data && searchQ.data.items.length > 0 && (
            <div className="table-wrap u-maxh-300px u-ovy-auto">
              <table className="term-table">
                <thead>
                  <tr><th>SYMBOL</th><th>SEGMENT</th><th>TYPE</th><th>SEC ID</th><th>LOT</th><th>EXPIRY</th><th>KIND</th><th /></tr>
                </thead>
                <tbody>
                  {searchQ.data.items.map((it) => (
                    <tr key={it.instrument_id}>
                      <td className="amber">{it.symbol}</td>
                      <td className="cyan">{it.segment}</td>
                      <td>{it.instrument_type}</td>
                      <td className="mono muted">{it.security_id || "—"}</td>
                      <td className="r">{it.lot_size ?? "—"}</td>
                      <td className="mono">{it.expiry || "—"}</td>
                      <td className="muted">{it.kind}</td>
                      <td>
                        <button className="btn btn-xs" title="Add to active watchlist" onClick={() => addToWatchlist(it)}>
                          <Plus size={11} /> WL
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      </HCell>

      {/* watchlists */}
      <HCell span={4}>
        <div className="panel">
          <div className="panel-head"><span>WATCHLISTS</span></div>
          <div className="panel-body u-d-flex u-fd-column u-gap-8px">
            <div className="u-d-flex u-gap-6px">
              <input
                className="input u-flex-1"
                placeholder="new watchlist name…"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}

              />
              <button
                className="btn btn-amber"
                disabled={createM.isPending || !newName.trim()}
                onClick={() => createM.mutate(newName.trim())}
              >
                CREATE
              </button>
            </div>
            {wlQ.isPending && <Loading />}
            {wlQ.isError && <ErrorCard err={wlQ.error} onRetry={() => void wlQ.refetch()} />}
            {wlQ.data && wlQ.data.items.length === 0 && (
              <div className="mono muted">NO WATCHLISTS YET.</div>
            )}
            {wlQ.data?.items.map((w) => (
              <div
                key={w.watchlist_id}
                role="button"
                tabIndex={0}
                style={{
                  display: "flex", gap: 8, alignItems: "center", padding: "5px 8px",
                  border: activeWl === w.watchlist_id ? "1px solid var(--amber)" : "1px solid var(--border)",
                  cursor: "pointer",
                }}
                onClick={() => setActiveWl(w.watchlist_id)}
                onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); setActiveWl(w.watchlist_id); } }}
              >
                <span className="amber mono">{w.name}</span>
                <span className="mono muted fs-micro">{w.item_count} items</span>
                <span className="u-flex-1" />
                <button
                  className="btn btn-xs btn-neg"
                  title="Delete"
                  onClick={(e) => { e.stopPropagation(); deleteM.mutate(w.watchlist_id); }}
                >
                  <Trash2 size={11} />
                </button>
              </div>
            ))}
          </div>
        </div>
      </HCell>

      <HCell span={12}>
        <div className="panel">
          <div className="panel-head">
            <span>{active ? `WATCHLIST · ${active.name}` : "WATCHLIST DETAIL"}</span>
            {active && (
              <input
                className="input u-w-140px"

                defaultValue={active.name}
                key={active.updated_at}
                onBlur={(e) => {
                  const v = e.target.value.trim();
                  if (v && v !== active.name) renameM.mutate({ wid: active.watchlist_id, name: v });
                }}
                title="Rename on blur"
              />
            )}
          </div>
          <div className="panel-body u-maxh-300px u-ovy-auto">
            {!active && <div className="mono muted">SELECT A WATCHLIST ON THE LEFT.</div>}
            {active && active.items.length === 0 && (
              <div className="mono muted">EMPTY — add instruments from search results with the ＋ WL button.</div>
            )}
            {active && active.items.length > 0 && (
              <div className="table-wrap">
                <table className="term-table">
                  <thead><tr><th>#</th><th>SYMBOL</th><th>SEGMENT</th><th>TYPE</th><th>SEC ID</th><th /></tr></thead>
                  <tbody>
                    {active.items.map((i, idx) => (
                      <tr key={i.instrument_id}>
                        <td className="muted">{idx + 1}</td>
                        <td className={i.in_master ? "amber" : "neg"}>{i.symbol ?? i.instrument_id}</td>
                        <td className="cyan">{i.segment ?? "—"}</td>
                        <td>{i.instrument_type ?? "—"}</td>
                        <td className="mono muted">{i.security_id || "—"}</td>
                        <td>
                          <button
                            className="btn btn-xs"
                            title="Remove"
                            onClick={() =>
                              removeM.mutate({
                                wid: active.watchlist_id,
                                ids: active.items.filter((x) => x.instrument_id !== i.instrument_id).map((x) => x.instrument_id),
                              })
                            }
                          >
                            ✕
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      </HCell>
    </HGrid>
  );
}
