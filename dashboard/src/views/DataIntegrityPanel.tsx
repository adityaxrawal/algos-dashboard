import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/client";
import { v1 } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { useTerminalStore } from "../store/terminalStore";
import { parseSymbols } from "./universe";

type Tab = "actions" | "universes" | "scan" | "series";
const col = { display: "flex", flexDirection: "column", gap: 3 } as const;
const lbl = (t: string) => <span className="muted mono" style={{ fontSize: "var(--fs-micro)" }}>{t}</span>;
const money = (v: number | null) => (v === null ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: 0 }));

function Actions() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const listQ = useQuery({ queryKey: ["v1", "corp-actions"], queryFn: () => v1.corporateActions() });
  const [symbol, setSymbol] = useState("");
  const [exDate, setExDate] = useState("");
  const [kind, setKind] = useState("split");
  const [factor, setFactor] = useState("");
  const [note, setNote] = useState("");
  const [checkSym, setCheckSym] = useState("");
  const anomalyQ = useQuery({
    queryKey: ["v1", "anomalies", checkSym],
    queryFn: () => v1.volumeAnomalies(checkSym),
    enabled: Boolean(checkSym),
    retry: false,
  });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["v1", "corp-actions"] });
  const addM = useMutation({
    mutationFn: () => v1.addCorporateAction({ symbol, ex_date: exDate, kind, factor: Number(factor), note }),
    onSuccess: () => { showToast("Corporate action recorded", "ok"); refresh(); void qc.invalidateQueries({ queryKey: ["v1", "anomalies"] }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const delM = useMutation({
    mutationFn: (id: string) => v1.deleteCorporateAction(id),
    onSuccess: refresh,
    onError: (e) => showToast(formatError(e), "err"),
  });
  const valid = symbol.trim() !== "" && /^\d{4}-\d{2}-\d{2}$/.test(exDate) && Number(factor) > 0 && Number(factor) !== 1;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }} data-testid="corp-actions">
      <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
        Dhan prices are already split/bonus-adjusted, but DAILY volume is raw. Record each event so backtests re-base daily volume.
        Factor = new shares per old share: 10:1 split → 10, 1:1 bonus → 2, 1:2 bonus → 1.5.
      </div>
      <div className="config-form-grid">
        <label style={col}>{lbl("SYMBOL")}<input className="input" data-testid="ca-symbol" value={symbol} onChange={(e) => setSymbol(e.target.value)} /></label>
        <label style={col}>{lbl("EX-DATE")}<input className="input" type="date" data-testid="ca-date" value={exDate} onChange={(e) => setExDate(e.target.value)} /></label>
        <label style={col}>{lbl("KIND")}
          <select className="select" value={kind} onChange={(e) => setKind(e.target.value)}><option value="split">split</option><option value="bonus">bonus</option></select>
        </label>
        <label style={col}>{lbl("FACTOR")}<input className="input" data-testid="ca-factor" inputMode="decimal" value={factor} onChange={(e) => setFactor(e.target.value)} /></label>
        <label style={col}>{lbl("NOTE")}<input className="input" value={note} onChange={(e) => setNote(e.target.value)} /></label>
      </div>
      <div><button className="btn btn-amber" data-testid="ca-add" disabled={!valid || addM.isPending} onClick={() => addM.mutate()}>RECORD</button></div>
      {listQ.isError && <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />}
      {listQ.data && (listQ.data.items.length === 0
        ? <div className="mono muted">No corporate actions recorded.</div>
        : (
          <table className="term-table">
            <thead><tr><th>SYMBOL</th><th>EX-DATE</th><th>KIND</th><th>FACTOR</th><th>NOTE</th><th /></tr></thead>
            <tbody>
              {listQ.data.items.map((a) => (
                <tr key={a.id}><td className="mono">{a.symbol}</td><td className="mono">{a.ex_date}</td><td className="mono">{a.kind}</td>
                  <td className="mono r">{a.factor}</td><td className="mono">{a.note}</td>
                  <td><button className="btn btn-xs btn-neg" onClick={() => { if (window.confirm(`Delete ${a.symbol} ${a.ex_date}?`)) delM.mutate(a.id); }}>DEL</button></td></tr>
              ))}
            </tbody>
          </table>
        ))}
      <div>
        {lbl("CHECK A SYMBOL FOR UNRECORDED EVENTS (looks for persistent steps in raw daily volume)")}
        <div style={{ display: "flex", gap: 6 }}>
          <input className="input" placeholder="TATASTEEL" data-testid="anomaly-symbol" onKeyDown={(e) => { if (e.key === "Enter") setCheckSym(e.currentTarget.value.trim().toUpperCase()); }} />
          <button className="btn btn-xs" onClick={(e) => setCheckSym(((e.currentTarget.previousSibling as HTMLInputElement).value || "").trim().toUpperCase())}>CHECK</button>
        </div>
        {anomalyQ.isError && <div className="mono muted">{formatError(anomalyQ.error)}</div>}
        {anomalyQ.data && (anomalyQ.data.items.length === 0
          ? <div className="mono muted" data-testid="anomaly-none">No volume steps found for {anomalyQ.data.symbol}.</div>
          : (
            <table className="term-table" data-testid="anomaly-table">
              <thead><tr><th>AROUND</th><th>VOLUME ×</th><th>SUGGESTED FACTOR</th><th /></tr></thead>
              <tbody>
                {anomalyQ.data.items.map((a) => (
                  <tr key={a.date}><td className="mono">{a.date.slice(0, 10)}</td><td className="mono r">{a.ratio.toFixed(2)}</td>
                    <td className="mono r">{a.suggested_factor ?? "—"}</td>
                    <td>{a.already_recorded ? <span className="muted mono">recorded</span> : (
                      <button className="btn btn-xs" onClick={() => { setSymbol(anomalyQ.data!.symbol); setExDate(a.date.slice(0, 10)); setFactor(String(a.suggested_factor ?? "")); }}>USE</button>)}</td></tr>
                ))}
              </tbody>
            </table>
          ))}
      </div>
    </div>
  );
}

function Universes() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const listQ = useQuery({ queryKey: ["v1", "universes"], queryFn: v1.universes });
  const [name, setName] = useState("");
  const [csv, setCsv] = useState("symbol,valid_from,valid_to\n");
  const [open, setOpen] = useState<string | null>(null);
  const rowsQ = useQuery({ queryKey: ["v1", "universe", open], queryFn: () => v1.universe(open!), enabled: Boolean(open) });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["v1", "universes"] });
  const saveM = useMutation({
    mutationFn: () => v1.saveUniverse(name.trim(), csv),
    onSuccess: (r) => { showToast(`Saved ${r.name}: ${r.n_symbols} symbols`, "ok"); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const delM = useMutation({ mutationFn: (n: string) => v1.deleteUniverse(n), onSuccess: () => { setOpen(null); refresh(); }, onError: (e) => showToast(formatError(e), "err") });
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }} data-testid="universes">
      <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
        A point-in-time universe is index membership with validity windows (CSV: symbol,valid_from,valid_to). Backtests restricted to one never
        trade a symbol outside its membership window — that is the survivorship-bias control. You maintain the file; the platform enforces it.
      </div>
      <label style={col}>{lbl("NAME")}<input className="input" data-testid="uni-name" placeholder="nifty50-2024" value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label style={col}>{lbl("CSV")}<textarea className="input" data-testid="uni-csv" rows={6} value={csv} onChange={(e) => setCsv(e.target.value)} style={{ fontFamily: "var(--font-mono)" }} /></label>
      <div><button className="btn btn-amber" data-testid="uni-save" disabled={!name.trim() || saveM.isPending} onClick={() => saveM.mutate()}>SAVE UNIVERSE</button></div>
      {listQ.isError && <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />}
      {listQ.data && listQ.data.items.length === 0 && <div className="mono muted">No universes stored.</div>}
      {listQ.data && listQ.data.items.length > 0 && (
        <table className="term-table">
          <thead><tr><th>NAME</th><th>SYMBOLS</th><th>ROWS</th><th>COVERS</th><th /></tr></thead>
          <tbody>
            {listQ.data.items.map((u) => (
              <tr key={u.name}><td className="mono cyan">{u.name}</td><td className="mono r">{u.n_symbols}</td><td className="mono r">{u.n_rows}</td>
                <td className="mono">{u.from} → {u.to}</td>
                <td style={{ whiteSpace: "nowrap" }}>
                  <button className="btn btn-xs" onClick={() => setOpen(open === u.name ? null : u.name)}>{open === u.name ? "HIDE" : "VIEW"}</button>{" "}
                  <button className="btn btn-xs btn-neg" onClick={() => { if (window.confirm(`Delete universe ${u.name}?`)) delM.mutate(u.name); }}>DEL</button></td></tr>
            ))}
          </tbody>
        </table>
      )}
      {open && rowsQ.data && (
        <div style={{ maxHeight: 220, overflow: "auto" }}>
          <table className="term-table"><tbody>{rowsQ.data.rows.map((r, i) => <tr key={i}><td className="mono">{r.symbol}</td><td className="mono">{r.valid_from}</td><td className="mono">{r.valid_to}</td></tr>)}</tbody></table>
        </div>
      )}
    </div>
  );
}

function Scan() {
  const unisQ = useQuery({ queryKey: ["v1", "universes"], queryFn: v1.universes });
  const [symbols, setSymbols] = useState("");
  const [asOf, setAsOf] = useState("");
  const [name, setName] = useState("");
  const [adv, setAdv] = useState("5000000");
  const [price, setPrice] = useState("0");
  const [win, setWin] = useState("20");
  const list = parseSymbols(symbols);
  const m = useMutation({
    mutationFn: () => v1.scanUniverse({ symbols: list.join(","), as_of: asOf || undefined, name: name || undefined, min_adv_inr: Number(adv), min_price: Number(price), window: Number(win) }),
  });
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }} data-testid="scan">
      <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>Which candidates are liquid enough on a date, and why not. Uses stored daily bars (volume re-based for recorded actions).</div>
      <label style={col}>{lbl("CANDIDATE SYMBOLS")}<input className="input" data-testid="scan-symbols" placeholder="RELIANCE, TCS, INFY" value={symbols} onChange={(e) => setSymbols(e.target.value)} /></label>
      <div className="config-form-grid">
        <label style={col}>{lbl("AS OF (blank = today)")}<input className="input" type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label>
        <label style={col}>{lbl("POINT-IN-TIME INDEX")}
          <select className="select" value={name} onChange={(e) => setName(e.target.value)}><option value="">None</option>{(unisQ.data?.items ?? []).map((u) => <option key={u.name}>{u.name}</option>)}</select>
        </label>
        <label style={col}>{lbl("MIN TURNOVER ₹ / DAY")}<input className="input" inputMode="decimal" value={adv} onChange={(e) => setAdv(e.target.value)} /></label>
        <label style={col}>{lbl("MIN PRICE ₹")}<input className="input" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} /></label>
        <label style={col}>{lbl("WINDOW (days)")}<input className="input" inputMode="numeric" value={win} onChange={(e) => setWin(e.target.value)} /></label>
      </div>
      <div><button className="btn btn-amber" data-testid="scan-run" disabled={list.length === 0 || m.isPending} onClick={() => m.mutate()}>{m.isPending ? "SCANNING…" : "SCAN"}</button></div>
      {m.isError && <ErrorCard err={m.error} onRetry={() => m.mutate()} />}
      {m.data && (
        <>
          <div className="mono" data-testid="scan-summary">{m.data.n_eligible} of {m.data.items.length} eligible on {m.data.as_of}</div>
          <table className="term-table">
            <thead><tr><th>SYMBOL</th><th /><th>AVG TURNOVER ₹</th><th>LAST CLOSE</th><th>WHY NOT</th></tr></thead>
            <tbody>
              {m.data.items.map((r) => (
                <tr key={r.symbol}><td className="mono">{r.symbol}</td><td className={`mono ${r.eligible ? "pos" : "neg"}`}>{r.eligible ? "IN" : "OUT"}</td>
                  <td className="mono r">{money(r.adv_inr)}</td><td className="mono r">{r.last_close?.toFixed(2) ?? "—"}</td><td className="mono muted">{r.reason}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

function SeriesTab() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const listQ = useQuery({ queryKey: ["v1", "data-series"], queryFn: v1.dataSeries });
  const [name, setName] = useState("");
  const [csv, setCsv] = useState("date,value\n");
  const refresh = () => void qc.invalidateQueries({ queryKey: ["v1", "data-series"] });
  const put = useMutation({
    mutationFn: () => v1.putSeries(name.trim(), csv),
    onSuccess: (r) => { showToast(`Saved ${r.name}: ${r.rows} rows to ${r.last}`, "ok"); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const inbox = useMutation({
    mutationFn: () => v1.importSeriesInbox(),
    onSuccess: (r) => { showToast(`Inbox: ${r.imported.length} imported, ${r.failed.length} failed${r.failed[0] ? ` (${r.failed[0].file}: ${r.failed[0].error})` : ""}`, r.failed.length ? "err" : "ok"); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const del = useMutation({ mutationFn: (n: string) => v1.deleteSeries(n), onSuccess: refresh, onError: (e) => showToast(formatError(e), "err") });
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }} data-testid="series-tab">
      <div className="mono muted" style={{ fontSize: "var(--fs-micro)" }}>
        Daily numbers you own (FII/DII net flows, India VIX, …). Strategies read them with <b>ctx.series(name)</b> and only ever see values dated BEFORE the current day.
        Dhan has no market-wide FII/DII feed and this platform does not scrape exchange sites — paste an export below, or drop <b>&lt;name&gt;.csv</b> into
        <b> data/series_inbox/</b> and press IMPORT INBOX.
      </div>
      <label style={col}>{lbl("SERIES NAME (lowercase, digits, _)")}<input className="input" data-testid="series-name" placeholder="fii_net" value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label style={col}>{lbl("CSV (header: date,value — ISO dates)")}<textarea className="input" data-testid="series-csv" rows={6} value={csv} onChange={(e) => setCsv(e.target.value)} style={{ fontFamily: "var(--font-mono)" }} /></label>
      <div style={{ display: "flex", gap: 8 }}>
        <button className="btn btn-amber" data-testid="series-save" disabled={!name.trim() || put.isPending} onClick={() => put.mutate()}>SAVE / UPDATE SERIES</button>
        <button className="btn" data-testid="series-inbox" disabled={inbox.isPending} onClick={() => inbox.mutate()}>IMPORT INBOX</button>
      </div>
      {listQ.isError && <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />}
      {listQ.data && listQ.data.items.length === 0 && <div className="mono muted">No series stored.</div>}
      {listQ.data && listQ.data.items.length > 0 && (
        <table className="term-table">
          <thead><tr><th>NAME</th><th>ROWS</th><th>FIRST</th><th>LAST</th><th>SOURCE</th><th /></tr></thead>
          <tbody>
            {listQ.data.items.map((i) => (
              <tr key={i.name}><td className="mono cyan">{i.name}</td><td className="mono r">{i.rows}</td><td className="mono">{i.first}</td><td className="mono">{i.last}</td>
                <td className="mono muted">{i.source}</td>
                <td><button className="btn btn-xs btn-neg" onClick={() => { if (window.confirm(`Delete series ${i.name}?`)) del.mutate(i.name); }}>DEL</button></td></tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** F6 section: corporate actions (daily-volume basis), point-in-time universes and the liquidity scanner. */
export function DataIntegrityPanel() {
  const [tab, setTab] = useState<Tab>("actions");
  return (
    <div className="panel" data-testid="data-integrity">
      <div className="panel-head">
        <span>DATA INTEGRITY — CORPORATE ACTIONS · UNIVERSES · LIQUIDITY · ALT DATA</span>
        <div style={{ display: "flex", gap: 4 }}>
          {([["actions", "CORPORATE ACTIONS"], ["universes", "UNIVERSES"], ["scan", "LIQUIDITY SCAN"], ["series", "ALT DATA"]] as const).map(([id, label]) => (
            <button key={id} className={`btn btn-xs ${tab === id ? "btn-amber" : ""}`} onClick={() => setTab(id)}>{label}</button>
          ))}
        </div>
      </div>
      <div className="panel-body">
        {tab === "actions" && <Actions />}
        {tab === "universes" && <Universes />}
        {tab === "scan" && <Scan />}
        {tab === "series" && <SeriesTab />}
      </div>
    </div>
  );
}
