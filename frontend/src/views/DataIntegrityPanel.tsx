import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../api/errors";
import { v1 } from "../api/v1";
import { ErrorCard } from "../components/terminal/QueryStates";
import { HCell, HGrid, Panel } from "../components/ui";
import { DataTable } from "../components/ui/DataTable";
import { useTerminalStore } from "../store/terminalStore";
import { universeBadge } from "../utils/researchNotice";
import { parseSymbols } from "../utils/symbols";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;
const money = (v: number | null) => (v === null ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: 0 }));

type AnomalyData = Awaited<ReturnType<typeof v1.volumeAnomalies>>;

function AnomalyTable({
  data,
  onUseAnomaly,
}: {
  data: AnomalyData;
  onUseAnomaly: (sym: string, exDate: string, factor: string) => void;
}) {
  if (data.items.length === 0) {
    return <div className="mono muted" data-testid="anomaly-none">No volume steps found for {data.symbol}.</div>;
  }
  return (
    <table className="term-table" data-testid="anomaly-table">
      <thead><tr><th>AROUND</th><th>VOLUME ×</th><th>SUGGESTED FACTOR</th><th /></tr></thead>
      <tbody>
        {data.items.map((a) => (
          <tr key={a.date}>
            <td className="mono">{a.date.slice(0, 10)}</td>
            <td className="mono r">{a.ratio.toFixed(2)}</td>
            <td className="mono r">{a.suggested_factor ?? "—"}</td>
            <td>
              {a.already_recorded ? <span className="muted mono">recorded</span> : (
                <button className="btn btn-xs" onClick={() => onUseAnomaly(data.symbol, a.date.slice(0, 10), String(a.suggested_factor ?? ""))}>USE</button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function AnomalyChecker({
  onUseAnomaly,
}: {
  onUseAnomaly: (sym: string, exDate: string, factor: string) => void;
}) {
  const [checkSym, setCheckSym] = useState("");
  const anomalyQ = useQuery({
    queryKey: ["v1", "anomalies", checkSym],
    queryFn: () => v1.volumeAnomalies(checkSym),
    enabled: Boolean(checkSym),
    retry: false,
  });
  return (
    <div>
      <label htmlFor="anomaly-symbol" className="muted mono fs-micro">CHECK A SYMBOL FOR UNRECORDED EVENTS (looks for persistent steps in raw daily volume)</label>
      <div className="u-d-flex u-gap-6px">
        <input
          id="anomaly-symbol"
          className="input"
          placeholder="TATASTEEL"
          data-testid="anomaly-symbol"
          onKeyDown={(e) => { if (e.key === "Enter") setCheckSym(e.currentTarget.value.trim().toUpperCase()); }}
        />
        <button className="btn btn-xs" onClick={(e) => setCheckSym(((e.currentTarget.previousSibling as HTMLInputElement).value || "").trim().toUpperCase())}>CHECK</button>
      </div>
      {anomalyQ.isError && <div className="mono muted">{formatError(anomalyQ.error)}</div>}
      {anomalyQ.data && <AnomalyTable data={anomalyQ.data} onUseAnomaly={onUseAnomaly} />}
    </div>
  );
}

function isCorpActionValid(symbol: string, exDate: string, factor: string) {
  if (symbol.trim() === "" || !/^\d{4}-\d{2}-\d{2}$/.test(exDate)) return false;
  const f = Number(factor);
  return f > 0 && f !== 1;
}

function CorpActionFields({
  symbol, setSymbol, exDate, setExDate, kind, setKind, factor, setFactor, note, setNote,
}: {
  symbol: string; setSymbol: (v: string) => void;
  exDate: string; setExDate: (v: string) => void;
  kind: string; setKind: (v: string) => void;
  factor: string; setFactor: (v: string) => void;
  note: string; setNote: (v: string) => void;
}) {
  return (
    <div className="config-form-grid">
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SYMBOL")}<input className="input" data-testid="ca-symbol" value={symbol} onChange={(e) => setSymbol(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("EX-DATE")}<input className="input" type="date" data-testid="ca-date" value={exDate} onChange={(e) => setExDate(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("KIND")}
        <select className="select" value={kind} onChange={(e) => setKind(e.target.value)}><option value="split">split</option><option value="bonus">bonus</option></select>
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("FACTOR")}<input className="input" data-testid="ca-factor" inputMode="decimal" value={factor} onChange={(e) => setFactor(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("NOTE")}<input className="input" value={note} onChange={(e) => setNote(e.target.value)} /></label>
    </div>
  );
}

function Actions() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const listQ = useQuery({ queryKey: ["v1", "corp-actions"], queryFn: () => v1.corporateActions() });
  const [symbol, setSymbol] = useState("");
  const [exDate, setExDate] = useState("");
  const [kind, setKind] = useState("split");
  const [factor, setFactor] = useState("");
  const [note, setNote] = useState("");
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
  const canRecord = isCorpActionValid(symbol, exDate, factor) && !addM.isPending;
  return (
    <div className="stack" data-testid="corp-actions">
      <div className="mono muted fs-micro">
        Dhan prices are already split/bonus-adjusted, but DAILY volume is raw. Record each event so backtests re-base daily volume.
        Factor = new shares per old share: 10:1 split → 10, 1:1 bonus → 2, 1:2 bonus → 1.5.
      </div>
      <CorpActionFields symbol={symbol} setSymbol={setSymbol} exDate={exDate} setExDate={setExDate} kind={kind} setKind={setKind} factor={factor} setFactor={setFactor} note={note} setNote={setNote} />
      <div><button className="btn btn-amber" data-testid="ca-add" disabled={!canRecord} onClick={() => addM.mutate()}>RECORD</button></div>
      <DataTable
        query={listQ}
        items={listQ.data?.items}
        emptyText="No corporate actions recorded."
        headers={["SYMBOL", "EX-DATE", "KIND", "FACTOR", "NOTE", ""]}
        renderRow={(a) => (
          <tr key={a.id}><td className="mono">{a.symbol}</td><td className="mono">{a.ex_date}</td><td className="mono">{a.kind}</td>
            <td className="mono r">{a.factor}</td><td className="mono">{a.note}</td>
            <td><button className="btn btn-xs btn-neg" onClick={() => { if (window.confirm(`Delete ${a.symbol} ${a.ex_date}?`)) delM.mutate(a.id); }}>DEL</button></td></tr>
        )}
      />
      <AnomalyChecker onUseAnomaly={(s, d, f) => { setSymbol(s); setExDate(d); setFactor(f); }} />
    </div>
  );
}

type UniverseSummary = Awaited<ReturnType<typeof v1.universes>>["items"][number];

function UniverseActionBtn({ locked, title, onDelete }: { locked: boolean; title?: string; onDelete: () => void }) {
  if (locked) return <span className="mono muted fs-micro" title={title}>rebuild: algod constituents-build</span>;
  return <button className="btn btn-xs btn-neg" onClick={onDelete}>DEL</button>;
}

function universeRowMeta(u: UniverseSummary) {
  const badge = universeBadge(u);
  return {
    badge,
    hashTitle: u.content_hash ?? undefined,
    versionText: badge.version ?? "—",
  };
}

function UniverseRow({ u, isOpen, onToggle, onDelete }: { u: UniverseSummary; isOpen: boolean; onToggle: () => void; onDelete: () => void }) {
  const { badge, hashTitle, versionText } = universeRowMeta(u);
  const toggleLbl = isOpen ? "HIDE" : "VIEW";
  return (
    <tr>
      <td className="mono cyan">
        {u.name}
        {badge.locked && <span className="badge badge-muted" title={badge.title} data-testid={`uni-lock-${u.name}`}> LOCKED</span>}
      </td>
      <td className="mono r">{u.n_symbols}</td>
      <td className="mono r">{u.n_rows}</td>
      <td className="mono">{u.from} → {u.to}</td>
      <td className="mono muted" title={hashTitle}>{versionText}</td>
      <td className="u-ws-nowrap">
        <button className="btn btn-xs" onClick={onToggle}>{toggleLbl}</button>{" "}
        <UniverseActionBtn locked={badge.locked} title={badge.title} onDelete={onDelete} />
      </td>
    </tr>
  );
}

function UniversesListTable({
  items,
  open,
  onToggle,
  onDelete,
}: {
  items: UniverseSummary[] | undefined;
  open: string | null;
  onToggle: (name: string) => void;
  onDelete: (name: string) => void;
}) {
  if (!items) return null;
  if (items.length === 0) return <div className="mono muted">No universes stored.</div>;
  return (
    <table className="term-table">
      <thead><tr><th>NAME</th><th>SYMBOLS</th><th>ROWS</th><th>COVERS</th><th>VERSION</th><th /></tr></thead>
      <tbody>
        {items.map((u) => (
          <UniverseRow
            key={u.name}
            u={u}
            isOpen={open === u.name}
            onToggle={() => onToggle(u.name)}
            onDelete={() => onDelete(u.name)}
          />
        ))}
      </tbody>
    </table>
  );
}

function UniverseMembersPreview({ open }: { open: string | null }) {
  const rowsQ = useQuery({ queryKey: ["v1", "universe", open], queryFn: () => v1.universe(open!), enabled: Boolean(open) });
  if (!open || !rowsQ.data) return null;
  return (
    <div className="u-maxh-220px u-ov-auto">
      <table className="term-table">
        <tbody>
          {rowsQ.data.rows.map((r, i) => (
            <tr key={i}><td className="mono">{r.symbol}</td><td className="mono">{r.valid_from}</td><td className="mono">{r.valid_to}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function useUniverseMutations(name: string, csv: string, onDeleted: () => void) {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const refresh = () => void qc.invalidateQueries({ queryKey: ["v1", "universes"] });
  const saveM = useMutation({
    mutationFn: () => v1.saveUniverse(name.trim(), csv),
    onSuccess: (r) => { showToast(`Saved ${r.name}: ${r.n_symbols} symbols`, "ok"); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const delM = useMutation({
    mutationFn: (n: string) => v1.deleteUniverse(n),
    onSuccess: () => { onDeleted(); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return { saveM, delM };
}

function isLockedUniverseName(items: UniverseSummary[] | undefined, name: string) {
  if (!items) return false;
  const trimmed = name.trim();
  return items.some((u) => u.name === trimmed && u.read_only);
}

function UniversesSaveBar({ name, locked, busy, onSave }: { name: string; locked: boolean; busy: boolean; onSave: () => void }) {
  const disabled = !name.trim() || busy || locked;
  return (
    <div>
      <button className="btn btn-amber" data-testid="uni-save" disabled={disabled} onClick={onSave}>SAVE UNIVERSE</button>
      {locked && <span className="mono neg fs-chrome"> {name.trim()} is generated and read-only — pick another name.</span>}
    </div>
  );
}

function Universes() {
  const listQ = useQuery({ queryKey: ["v1", "universes"], queryFn: v1.universes });
  const [name, setName] = useState("");
  const [csv, setCsv] = useState("symbol,valid_from,valid_to\n");
  const [open, setOpen] = useState<string | null>(null);
  const { saveM, delM } = useUniverseMutations(name, csv, () => setOpen(null));
  const items = listQ.data?.items;
  const lockedName = isLockedUniverseName(items, name);

  return (
    <div className="stack" data-testid="universes">
      <div className="mono muted fs-micro">
        A point-in-time universe is index membership with validity windows (CSV: symbol,valid_from,valid_to). Backtests restricted to one never
        trade a symbol outside its membership window — that is the survivorship-bias control. You maintain the file; the platform enforces it.
      </div>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("NAME")}<input className="input" data-testid="uni-name" placeholder="nifty50-2024" value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("CSV")}<textarea className="input u-ff-font-mono" data-testid="uni-csv" rows={6} value={csv} onChange={(e) => setCsv(e.target.value)} /></label>
      <UniversesSaveBar name={name} locked={lockedName} busy={saveM.isPending} onSave={() => saveM.mutate()} />
      {listQ.isError && <ErrorCard err={listQ.error} onRetry={() => void listQ.refetch()} />}
      <UniversesListTable
        items={items}
        open={open}
        onToggle={(n) => setOpen(open === n ? null : n)}
        onDelete={(n) => { if (window.confirm(`Delete universe ${n}?`)) delM.mutate(n); }}
      />
      <UniverseMembersPreview open={open} />
    </div>
  );
}

type ScanData = Awaited<ReturnType<typeof v1.scanUniverse>>;

function ScanResultsTable({ data }: { data: ScanData }) {
  return (
    <>
      <div className="mono" data-testid="scan-summary">{data.n_eligible} of {data.items.length} eligible on {data.as_of}</div>
      <table className="term-table">
        <thead><tr><th>SYMBOL</th><th /><th>AVG TURNOVER ₹</th><th>LAST CLOSE</th><th>WHY NOT</th></tr></thead>
        <tbody>
          {data.items.map((r) => (
            <tr key={r.symbol}>
              <td className="mono">{r.symbol}</td>
              <td className={`mono ${r.eligible ? "pos" : "neg"}`}>{r.eligible ? "IN" : "OUT"}</td>
              <td className="mono r">{money(r.adv_inr)}</td>
              <td className="mono r">{r.last_close?.toFixed(2) ?? "—"}</td>
              <td className="mono muted">{r.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function ScanFormGrid({
  asOf, setAsOf, name, setName, universes, adv, setAdv, price, setPrice, win, setWin,
}: {
  asOf: string; setAsOf: (v: string) => void;
  name: string; setName: (v: string) => void;
  universes: UniverseSummary[] | undefined;
  adv: string; setAdv: (v: string) => void;
  price: string; setPrice: (v: string) => void;
  win: string; setWin: (v: string) => void;
}) {
  const list = universes ?? [];
  return (
    <div className="config-form-grid">
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("AS OF (blank = today)")}<input className="input" type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("POINT-IN-TIME INDEX")}
        <select className="select" value={name} onChange={(e) => setName(e.target.value)}><option value="">None</option>{list.map((u) => <option key={u.name}>{u.name}</option>)}</select>
      </label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MIN TURNOVER ₹ / DAY")}<input className="input" inputMode="decimal" value={adv} onChange={(e) => setAdv(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MIN PRICE ₹")}<input className="input" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} /></label>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("WINDOW (days)")}<input className="input" inputMode="numeric" value={win} onChange={(e) => setWin(e.target.value)} /></label>
    </div>
  );
}

function buildScanParams(list: string[], asOf: string, name: string, adv: string, price: string, win: string) {
  return {
    symbols: list.join(","),
    as_of: asOf || undefined,
    name: name || undefined,
    min_adv_inr: Number(adv),
    min_price: Number(price),
    window: Number(win),
  };
}

function ScanOutput({
  isError,
  error,
  data,
  onRetry,
}: {
  isError: boolean;
  error: unknown;
  data: ScanData | undefined;
  onRetry: () => void;
}) {
  if (isError) return <ErrorCard err={error} onRetry={onRetry} />;
  if (data) return <ScanResultsTable data={data} />;
  return null;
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
  const m = useMutation({ mutationFn: () => v1.scanUniverse(buildScanParams(list, asOf, name, adv, price, win)) });
  const btnDisabled = list.length === 0 || m.isPending;
  return (
    <div className="stack" data-testid="scan">
      <div className="mono muted fs-micro">Which candidates are liquid enough on a date, and why not. Uses stored daily bars (volume re-based for recorded actions).</div>
      <label className="u-d-flex u-fd-column u-gap-3px">{lbl("CANDIDATE SYMBOLS")}<input className="input" data-testid="scan-symbols" placeholder="RELIANCE, TCS, INFY" value={symbols} onChange={(e) => setSymbols(e.target.value)} /></label>
      <ScanFormGrid asOf={asOf} setAsOf={setAsOf} name={name} setName={setName} universes={unisQ.data?.items} adv={adv} setAdv={setAdv} price={price} setPrice={setPrice} win={win} setWin={setWin} />
      <div><button className="btn btn-amber" data-testid="scan-run" disabled={btnDisabled} onClick={() => m.mutate()}>{m.isPending ? "SCANNING…" : "SCAN"}</button></div>
      <ScanOutput isError={m.isError} error={m.error} data={m.data} onRetry={() => m.mutate()} />
    </div>
  );
}

/** F6 section: corporate actions (daily-volume basis), point-in-time universes and the liquidity scanner — one nested grid, no tabs. */
export function DataIntegrityPanel() {
  return (
    <div className="stack" data-testid="data-integrity">
      <div className="hg-title mono"><span className="amber">DATA INTEGRITY</span><span className="muted">corporate actions · universes · liquidity</span></div>
      <HGrid>
        <HCell span={5}><Panel title="CORPORATE ACTIONS"><Actions /></Panel></HCell>
        <HCell span={7}><Panel title="UNIVERSES"><Universes /></Panel></HCell>
        <HCell span={12}><Panel title="LIQUIDITY SCAN"><Scan /></Panel></HCell>
      </HGrid>
    </div>
  );
}
