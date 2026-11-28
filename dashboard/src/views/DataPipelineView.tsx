import { useEffect, useState } from "react";
import { Download, RefreshCw, Save } from "lucide-react";
import { api } from "../api/client";
import { useTrackedJob } from "../hooks/useTrackedJob";
import { useTerminalStore } from "../store/terminalStore";
import type { DataStoreRow } from "../types/terminal";
import { fmtAge } from "../utils/format";

export function DataPipelineView() {
  const showToast = useTerminalStore((s) => s.showToast);
  const [inventory, setInventory] = useState<DataStoreRow[]>([]);
  const [eventsRaw, setEventsRaw] = useState("");

  const [kind, setKind] = useState<"daily" | "intraday">("daily");
  const [symbol, setSymbol] = useState("NIFTY");
  const [securityId, setSecurityId] = useState("13");
  const [segment, setSegment] = useState("IDX_I");
  const [instrument, setInstrument] = useState("INDEX");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  // Bar interval in minutes — only meaningful for intraday fetches (API default 5).
  const [intervalMin, setIntervalMin] = useState("5");

  const loadAll = async () => {
    try {
      const [inv, ev] = await Promise.all([api.dataStore(), api.events()]);
      setInventory(inv);
      setEventsRaw(ev.raw || "");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const { submitJob } = useTrackedJob({
    onCompleted: async (job) => {
      await loadAll();
      showToast(`Job ${job.kind} completed`, "ok");
    },
  });

  const refreshMaster = (seg: string) =>
    submitJob(() => api.submitInstrumentsRefresh(seg), `Instrument refresh (${seg}) queued: {id}`);

  const fetchBars = () => {
    if (fromDate && toDate && fromDate > toDate) {
      showToast("FROM date must be on or before TO date", "err");
      return;
    }
    const iv = Number(intervalMin);
    return submitJob(
      () =>
        api.submitDataFetch({
          kind,
          symbol,
          security_id: securityId,
          segment,
          instrument,
          // `interval` (bar minutes) only applies to intraday; daily uses store.save.
          ...(kind === "intraday" && Number.isFinite(iv) && iv > 0 ? { interval: iv } : {}),
          from_date: fromDate || null,
          to_date: toDate || null,
        }),
      "Data fetch job {id} queued",
    );
  };

  const populateDemo = () => submitJob(() => api.submitDemoPopulate(), "Demo bars job {id} queued");

  const saveEvents = async () => {
    try {
      await api.saveEvents(eventsRaw);
      showToast("Saved config/events.csv", "ok");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "err");
    }
  };

  return (
    <div className="view-data">
      {/* Ingestion & Instrument Master Controls */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-head">
            <span>DHAN HISTORICAL &amp; INTRADAY INGESTION</span>
          </div>
          <div className="panel-body" style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 6 }}>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              KIND
              <select className="select" style={{ width: "100%" }} value={kind} onChange={(e) => setKind(e.target.value as "daily" | "intraday")}>
                <option value="daily">DAILY HISTORY</option>
                <option value="intraday">5-DAY INTRADAY (5m)</option>
              </select>
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              SYMBOL
              <input className="input" style={{ width: "100%" }} value={symbol} onChange={(e) => setSymbol(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              SECURITY ID
              <input className="input" style={{ width: "100%" }} value={securityId} onChange={(e) => setSecurityId(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              SEGMENT
              <select className="select" style={{ width: "100%" }} value={segment} onChange={(e) => setSegment(e.target.value)}>
                <option value="IDX_I">IDX_I</option>
                <option value="NSE_EQ">NSE_EQ</option>
                <option value="NSE_FNO">NSE_FNO</option>
              </select>
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              INSTRUMENT
              <input className="input" style={{ width: "100%" }} value={instrument} onChange={(e) => setInstrument(e.target.value)} />
            </label>
            {kind === "intraday" && (
              <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
                INTERVAL (MIN)
                <input
                  className="input"
                  type="number"
                  min={1}
                  style={{ width: "100%" }}
                  value={intervalMin}
                  onChange={(e) => setIntervalMin(e.target.value)}
                />
              </label>
            )}
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              FROM (OPT)
              <input className="input" type="date" style={{ width: "100%" }} value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
            </label>
            <label className="mono" style={{ fontSize: "var(--fs-micro)" }}>
              TO (OPT)
              <input className="input" type="date" style={{ width: "100%" }} value={toDate} onChange={(e) => setToDate(e.target.value)} />
            </label>
            <div style={{ display: "flex", alignItems: "flex-end" }}>
              <button className="btn btn-amber" style={{ width: "100%", justifyContent: "center" }} onClick={fetchBars}>
                <Download size={11} /> FETCH BARS
              </button>
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <span>INSTRUMENT MASTER (DHAN CSV CACHE)</span>
          </div>
          <div className="panel-body" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <button className="btn btn-pos" onClick={() => refreshMaster("NSE_EQ")}>
              <RefreshCw size={11} /> REFRESH NSE_EQ
            </button>
            <button className="btn btn-amber" onClick={() => refreshMaster("NSE_FNO")}>
              <RefreshCw size={11} /> REFRESH NSE_FNO
            </button>
            <button className="btn" onClick={() => refreshMaster("IDX_I")}>
              <RefreshCw size={11} /> REFRESH IDX_I
            </button>
            <button className="btn" onClick={populateDemo}>
              LOAD DEMO BARS
            </button>
            <button className="btn" onClick={loadAll}>
              RELOAD STORE
            </button>
          </div>
        </div>
      </div>

      {/* BarStore Parquet Inventory + Events.csv */}
      <div className="grid-asymmetric">
        <div className="panel">
          <div className="panel-head">
            <span>BARSTORE PARQUET INVENTORY ({inventory.length} FILES)</span>
          </div>
          <div className="table-wrap">
            <table className="term-table">
              <thead>
                <tr>
                  <th>SYMBOL</th>
                  <th>TF</th>
                  <th className="r">BARS</th>
                  <th>FIRST TS</th>
                  <th>LAST TS</th>
                  <th className="r">SIZE KB</th>
                </tr>
              </thead>
              <tbody>
                {inventory.length === 0 ? (
                  <tr><td colSpan={6} className="c muted">BARSTORE EMPTY</td></tr>
                ) : (
                  inventory.map((r) => (
                    <tr key={`${r.symbol}-${r.timeframe}`}>
                      <td className="amber">
                        {r.symbol}
                        {(r.is_demo || r.symbol.startsWith("DEMO-")) && (
                          <span className="badge badge-cyan" style={{ marginLeft: 6 }}>DEMO</span>
                        )}
                      </td>
                      <td className="cyan">{r.timeframe}</td>
                      <td className="r">{r.bars.toLocaleString("en-IN")}</td>
                      <td className="muted">{r.first_ts || "—"}</td>
                      <td className="muted">
                        {r.last_ts ? `${r.last_ts} (${fmtAge(r.last_ts)})` : "—"}
                      </td>
                      <td className="r">{r.size_kb}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="panel">
          <div className="panel-head">
            <span>CONFIG / EVENTS.CSV (MACRO &amp; EXPIRY EXCLUSIONS)</span>
            <button className="btn btn-amber btn-xs" onClick={saveEvents}>
              <Save size={11} /> SAVE EVENTS
            </button>
          </div>
          <div className="panel-body" style={{ display: "flex", flexDirection: "column", flex: 1, minHeight: 0 }}>
            <textarea
              className="textarea"
              style={{ width: "100%", flex: 1, minHeight: 160, resize: "none" }}
              value={eventsRaw}
              onChange={(e) => setEventsRaw(e.target.value)}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
