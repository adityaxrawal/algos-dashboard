import { FnoChecksPanel } from "./FnoChecksPanel";
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatError } from "../../api/client";
import { v1, type FnoSyncResult } from "../../api/v1";
import { ErrorCard } from "../../components/terminal/QueryStates";
import { useTerminalStore } from "../../store/terminalStore";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
/** Rule weekday -1 = no expiries of this kind from that date (e.g. BANKNIFTY weeklies ended in Nov 2024). */
const dayName = (w: number) => (w < 0 ? "none" : DAYS[w] ?? String(w));
const Badge = ({ ok }: { ok: boolean }) => <span className={`badge ${ok ? "badge-pos" : "badge-neg"}`}>{ok ? "VERIFIED" : "UNVERIFIED"}</span>;

function Margins() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "settings"], queryFn: v1.settings });
  const [f, setF] = useState({ short: "", fut: "", exit: "", idx: "", spread: "" });
  useEffect(() => {
    const d = q.data?.defaults.fno;
    if (d) setF({ short: String(d.short_option_margin_pct * 100), fut: String(d.futures_margin_pct * 100), exit: String(d.expiry_exit_days), idx: String(d.index_expiry_exit_days), spread: String(d.option_spread_ticks) });
  }, [q.data]);
  const save = useMutation({
    mutationFn: () => v1.putSettings({ fno: { short_option_margin_pct: Number(f.short) / 100, futures_margin_pct: Number(f.fut) / 100, expiry_exit_days: Number(f.exit), index_expiry_exit_days: Number(f.idx), option_spread_ticks: Number(f.spread) } }),
    onSuccess: (s) => { qc.setQueryData(["v1", "settings"], s); showToast("F&O defaults saved", "ok"); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  return (
    <div className="panel" data-testid="fno-margins">
      <div className="panel-head"><span>F&amp;O BACKTEST DEFAULTS</span></div>
      <div className="panel-body">
        <div className="mono muted u-fs-micro u-mb-6px">
          Backtest margin is an APPROXIMATION, not Dhan's SPAN: short options tie up this % of the UNDERLYING's value, futures this % of notional. A short covered by a long option of
          the same expiry and type bought FIRST ties up only the strike gap. Live entries are checked against Dhan's real margin calculator instead.
        </div>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        <fieldset disabled={!q.data} className="u-b-0 u-p-0 u-m-0">
        <div className="config-form-grid">
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SHORT-OPTION MARGIN % OF UNDERLYING")}<input className="input" data-testid="m-short" inputMode="decimal" value={f.short} onChange={(e) => setF({ ...f, short: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("FUTURES MARGIN % OF NOTIONAL")}<input className="input" inputMode="decimal" value={f.fut} onChange={(e) => setF({ ...f, fut: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("STOCK F&O: CLOSE N DAYS BEFORE EXPIRY")}<input className="input" inputMode="numeric" value={f.exit} onChange={(e) => setF({ ...f, exit: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("INDEX F&O: CLOSE N DAYS BEFORE EXPIRY")}<input className="input" inputMode="numeric" value={f.idx} onChange={(e) => setF({ ...f, idx: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("OPTION BID-ASK SPREAD, TICKS (half paid per fill)")}<input className="input" data-testid="m-spread" inputMode="numeric" value={f.spread} onChange={(e) => setF({ ...f, spread: e.target.value })} /></label>
        </div>
        </fieldset>
        <div className="u-mt-8px"><button className="btn btn-amber" data-testid="m-save" disabled={save.isPending || !q.data} onClick={() => save.mutate()}>SAVE</button></div>
      </div>
    </div>
  );
}

function LotSizes() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "lot-sizes"], queryFn: () => v1.lotSizes() });
  const [r, setR] = useState({ symbol: "", effective_from: "", lot_size: "", verified: false, note: "" });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["v1", "lot-sizes"] });
  const put = useMutation({
    mutationFn: () => v1.putLotSize({ ...r, lot_size: Number(r.lot_size) }),
    onSuccess: () => { showToast("Lot size saved", "ok"); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const del = useMutation({ mutationFn: (x: { s: string; d: string }) => v1.deleteLotSize(x.s, x.d), onSuccess: refresh, onError: (e) => showToast(formatError(e), "err") });
  const ok = r.symbol.trim() !== "" && /^\d{4}-\d{2}-\d{2}$/.test(r.effective_from) && Number.isInteger(Number(r.lot_size)) && Number(r.lot_size) >= 1;
  return (
    <div className="panel" data-testid="fno-lots">
      <div className="panel-head"><span>LOT-SIZE HISTORY</span></div>
      <div className="panel-body">
        <div className="mono muted u-fs-micro u-mb-6px">
          Seeds are today's sizes applied to ALL dates and are UNVERIFIED. Lot sizes changed several times — enter each change from the NSE circular with its effective date and tick verified.
          A backtest touching an unverified entry says so in its warnings.
        </div>
        <div className="config-form-grid">
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SYMBOL")}<input className="input" data-testid="lot-symbol" value={r.symbol} onChange={(e) => setR({ ...r, symbol: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("EFFECTIVE FROM")}<input className="input" type="date" data-testid="lot-date" value={r.effective_from} onChange={(e) => setR({ ...r, effective_from: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("LOT SIZE")}<input className="input" data-testid="lot-size" inputMode="numeric" value={r.lot_size} onChange={(e) => setR({ ...r, lot_size: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SOURCE NOTE")}<input className="input" value={r.note} onChange={(e) => setR({ ...r, note: e.target.value })} /></label>
          <label className="u-d-flex u-fd-row u-gap-6px u-ai-center"><input type="checkbox" checked={r.verified} onChange={(e) => setR({ ...r, verified: e.target.checked })} />{lbl("VERIFIED")}</label>
        </div>
        <div className="u-m-8px-0"><button className="btn btn-amber" data-testid="lot-save" disabled={!ok || put.isPending} onClick={() => put.mutate()}>SAVE ENTRY</button></div>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.data && (
          <table className="term-table">
            <thead><tr><th>SYMBOL</th><th>EFFECTIVE</th><th>LOT</th><th /><th>NOTE</th><th /></tr></thead>
            <tbody>
              {q.data.items.map((x) => (
                <tr key={x.symbol + x.effective_from}><td className="mono">{x.symbol}</td><td className="mono">{x.effective_from}</td><td className="mono r">{x.lot_size}</td>
                  <td><Badge ok={x.verified} /></td><td className="mono muted">{x.note}</td>
                  <td><button className="btn btn-xs btn-neg" onClick={() => { if (window.confirm(`Delete ${x.symbol} from ${x.effective_from}?`)) del.mutate({ s: x.symbol, d: x.effective_from }); }}>DEL</button></td></tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function Expiries() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["v1", "expiry-rules"], queryFn: v1.expiryRules });
  const [r, setR] = useState({ underlying: "", kind: "weekly", effective_from: "", weekday: "3", verified: false });
  const [prev, setPrev] = useState({ underlying: "NIFTY", kind: "weekly", start: "", end: "" });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["v1", "expiry-rules"] });
  const put = useMutation({
    mutationFn: () => v1.putExpiryRule({ ...r, weekday: Number(r.weekday) }),
    onSuccess: () => { showToast("Expiry rule saved", "ok"); refresh(); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const del = useMutation({ mutationFn: (x: { u: string; k: string; d: string }) => v1.deleteExpiryRule(x.u, x.k, x.d), onSuccess: refresh, onError: (e) => showToast(formatError(e), "err") });
  const preview = useMutation({ mutationFn: () => v1.expiries(prev.underlying, prev.kind, prev.start, prev.end) });
  const ok = r.underlying.trim() !== "" && /^\d{4}-\d{2}-\d{2}$/.test(r.effective_from);
  return (
    <div className="panel" data-testid="fno-expiries">
      <div className="panel-head"><span>EXPIRY RULES</span></div>
      <div className="panel-body">
        <div className="mono muted u-fs-micro u-mb-6px">
          Weekday rules decide which date each contract expires (weekly: every such weekday; monthly: the last such weekday of the month), moved back over NSE holidays
          (only 2024–2026 holidays are known). Use <b>*</b> as the underlying for the stock-F&amp;O default. Seeds are UNVERIFIED — preview the dates and compare with NSE.
        </div>
        <div className="config-form-grid">
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("UNDERLYING (* = stocks)")}<input className="input" data-testid="exp-underlying" value={r.underlying} onChange={(e) => setR({ ...r, underlying: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("KIND")}<select className="select" value={r.kind} onChange={(e) => setR({ ...r, kind: e.target.value })}><option>weekly</option><option>monthly</option></select></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("EFFECTIVE FROM")}<input className="input" type="date" value={r.effective_from} onChange={(e) => setR({ ...r, effective_from: e.target.value })} /></label>
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("WEEKDAY")}<select className="select" value={r.weekday} onChange={(e) => setR({ ...r, weekday: e.target.value })}>{DAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}<option value={-1}>None (stops)</option></select></label>
          <label className="u-d-flex u-fd-row u-gap-6px u-ai-center"><input type="checkbox" checked={r.verified} onChange={(e) => setR({ ...r, verified: e.target.checked })} />{lbl("VERIFIED")}</label>
        </div>
        <div className="u-m-8px-0"><button className="btn btn-amber" data-testid="exp-save" disabled={!ok || put.isPending} onClick={() => put.mutate()}>SAVE RULE</button></div>
        {q.isError && <ErrorCard err={q.error} onRetry={() => void q.refetch()} />}
        {q.data && (
          <table className="term-table">
            <thead><tr><th>UNDERLYING</th><th>KIND</th><th>EFFECTIVE</th><th>WEEKDAY</th><th /><th /></tr></thead>
            <tbody>
              {q.data.items.map((x) => (
                <tr key={x.underlying + x.kind + x.effective_from}><td className="mono">{x.underlying}</td><td className="mono">{x.kind}</td><td className="mono">{x.effective_from}</td>
                  <td className="mono">{dayName(x.weekday)}</td><td><Badge ok={x.verified} /></td>
                  <td><button className="btn btn-xs btn-neg" onClick={() => { if (window.confirm("Delete this rule?")) del.mutate({ u: x.underlying, k: x.kind, d: x.effective_from }); }}>DEL</button></td></tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="mt-3">
          {lbl("PREVIEW GENERATED EXPIRY DATES (compare with NSE's calendar)")}
          <div className="config-form-grid">
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("UNDERLYING")}<input className="input" value={prev.underlying} onChange={(e) => setPrev({ ...prev, underlying: e.target.value })} /></label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("KIND")}<select className="select" value={prev.kind} onChange={(e) => setPrev({ ...prev, kind: e.target.value })}><option>weekly</option><option>monthly</option></select></label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("FROM")}<input className="input" type="date" data-testid="prev-start" value={prev.start} onChange={(e) => setPrev({ ...prev, start: e.target.value })} /></label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("TO")}<input className="input" type="date" data-testid="prev-end" value={prev.end} onChange={(e) => setPrev({ ...prev, end: e.target.value })} /></label>
          </div>
          <button className="btn btn-xs u-mt-6px" data-testid="prev-run" disabled={!prev.start || !prev.end || preview.isPending} onClick={() => preview.mutate()}>PREVIEW</button>
          {preview.isError && <div className="mono neg">{formatError(preview.error)}</div>}
          {preview.data && <div className="mono u-mt-6px" data-testid="prev-out">{preview.data.items.length ? preview.data.items.map((d) => `${d} (${DAYS[(new Date(d).getUTCDay() + 6) % 7]})`).join(" · ") : "no expiries in range"}</div>}
        </div>
      </div>
    </div>
  );
}

function DhanVerify() {
  const showToast = useTerminalStore((s) => s.showToast);
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => v1.syncFnoReference(),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["v1", "lot-sizes"] }); void qc.invalidateQueries({ queryKey: ["v1", "expiry-rules"] }); },
    onError: (e) => showToast(formatError(e), "err"),
  });
  const r: FnoSyncResult | undefined = m.data;
  const lots = r?.lot_sizes, rules = r?.expiry_rules;
  return (
    <div className="panel" data-testid="fno-verify">
      <div className="panel-head"><span>VERIFY AGAINST DHAN</span></div>
      <div className="panel-body">
        <div className="mono muted u-fs-micro u-mb-6px">
          Compares lot sizes and expiry weekdays with the cached Dhan NSE_FNO instrument master (sync instruments in F3 first). The master only describes
          <b> current</b> contracts, so verified rows start today; earlier history stays UNVERIFIED until you confirm it from NSE circulars.
        </div>
        <button className="btn btn-amber" data-testid="fno-verify-btn" disabled={m.isPending} onClick={() => m.mutate()}>VERIFY NOW</button>
        {r && lots && rules && (
          <div className="mono u-mt-8px u-fs-chrome u-lh-1-7" data-testid="fno-verify-result">
            <div>As of {r.as_of} · lot sizes: {lots.confirmed.length} confirmed, {lots.added.length} added, {lots.unchanged.length} already verified</div>
            {lots.changed.map((c) => <div key={c.symbol} className="neg">LOT CHANGED {c.symbol}: {c.was} → {c.now}</div>)}
            {lots.conflicts.length > 0 && <div className="neg">Mixed lot sizes (not changed): {lots.conflicts.join(", ")}</div>}
            <div>Expiry rules: {rules.confirmed.length} confirmed, {rules.unchanged.length} already verified</div>
            {rules.changed.map((c) => <div key={c.underlying + c.kind} className="neg">WEEKDAY CHANGED {c.underlying} {c.kind}: {dayName(c.was)} → {dayName(c.now)}</div>)}
            {rules.insufficient.map((c) => <div key={c.underlying + c.kind} className="muted">Not enough expiries to infer {c.underlying} {c.kind} ({c.distinct_dates})</div>)}
          </div>
        )}
      </div>
    </div>
  );
}

export function FnoTab() {
  return (
    <div className="stack">
      <Margins />
      <FnoChecksPanel />
      <DhanVerify />
      <LotSizes />
      <Expiries />
    </div>
  );
}
