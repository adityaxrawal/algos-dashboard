import { defaultKind, type FnoForm } from "./fnoTypes";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

/** F&O (index + stock) backtest block: underlyings, products, expiry, strike window, shorts and margin overrides. */
export function FnoFields({ value, onChange, live = false }: { value: FnoForm; onChange: (v: FnoForm) => void; live?: boolean }) {
  const set = (patch: Partial<FnoForm>) => onChange({ ...value, ...patch });
  const setU = (i: number, patch: Partial<FnoForm["underlyings"][number]>) =>
    set({ underlyings: value.underlyings.map((u, j) => (j === i ? { ...u, ...patch } : u)) });
  const toggleType = (t: "CE" | "PE") =>
    set({ types: value.types.includes(t) ? value.types.filter((x) => x !== t) : [...value.types, t] });
  return (
    <div data-testid="fno-fields">
      <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
        <input type="checkbox" data-testid="fno-enabled" checked={value.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
        {lbl(live ? "TRADE F&O (futures / options on indices and stocks) — contracts come from the Dhan instrument master, prices from live quotes" : "TRADE F&O (futures / options on indices and stocks) — data is fetched from Dhan on demand and cached")}
      </label>
      {value.enabled && (
        <div className="u-d-flex u-fd-column u-gap-8px u-mt-6px">
          <div>
            {lbl("UNDERLYINGS — Dhan security id of the underlying (e.g. NIFTY = 13, BANKNIFTY = 25); stocks are treated as physically settled")}
            {value.underlyings.map((u, i) => (
              <div key={i} className="u-d-flex u-gap-6px u-mt-4px">
                <label className="u-d-flex u-fd-column u-gap-3px"><span className="muted mono fs-micro">SYMBOL</span>
                  <input className="input" data-testid={`fno-sym-${i}`} placeholder="NIFTY" value={u.symbol}
                    onChange={(e) => setU(i, { symbol: e.target.value, kind: defaultKind(e.target.value) })} /></label>
                <label className="u-d-flex u-fd-column u-gap-3px"><span className="muted mono fs-micro">SECURITY ID</span>
                  <input className="input" data-testid={`fno-sid-${i}`} placeholder="e.g. 13" value={u.security_id} onChange={(e) => setU(i, { security_id: e.target.value })} /></label>
                <select className="select" value={u.kind} onChange={(e) => setU(i, { kind: e.target.value as "index" | "stock" })}>
                  <option value="index">index (cash-settled)</option><option value="stock">stock (physical → closed before expiry)</option>
                </select>
                <button className="btn btn-xs btn-neg" onClick={() => set({ underlyings: value.underlyings.filter((_, j) => j !== i) })}>✕</button>
              </div>
            ))}
            <button className="btn btn-xs u-mt-4px" data-testid="fno-add"
              onClick={() => set({ underlyings: [...value.underlyings, { symbol: "", security_id: "", kind: "index" }] })}>+ ADD UNDERLYING</button>
          </div>
          <div className="config-form-grid">
            <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
              <input type="checkbox" checked={value.options} onChange={(e) => set({ options: e.target.checked })} />{lbl("OPTIONS (intraday)")}
            </label>
            <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
              <input type="checkbox" checked={value.futures} onChange={(e) => set({ futures: e.target.checked })} />{lbl("FUTURES (daily bars only; separate run)")}
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("EXPIRY")}
              <select className="select" value={value.expiry_kind} onChange={(e) => set({ expiry_kind: e.target.value as "weekly" | "monthly" })}>
                <option value="weekly">weekly</option><option value="monthly">monthly</option>
              </select>
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("EXPIRY CODE (1 = nearest)")}<input className="input" inputMode="numeric" value={value.expiry_code} onChange={(e) => set({ expiry_code: e.target.value })} /></label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("STRIKES EACH SIDE OF ATM (0–10; Dhan: ±3 beyond near-expiry index)")}
              <input className="input" data-testid="fno-offsets" inputMode="numeric" value={value.offsets} onChange={(e) => set({ offsets: e.target.value })} />
            </label>
            <label className="u-d-flex u-fd-column u-gap-3px">{lbl("OPTION BAR INTERVAL (min) — must equal the timeframe")}
              <input className="input" data-testid="fno-interval" inputMode="numeric" value={value.interval} onChange={(e) => set({ interval: e.target.value })} />
            </label>
            <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
              <input type="checkbox" checked={value.types.includes("CE")} onChange={() => toggleType("CE")} />{lbl("CALLS")}
              <input type="checkbox" checked={value.types.includes("PE")} onChange={() => toggleType("PE")} />{lbl("PUTS")}
            </label>
            <label className="u-d-flex u-fd-row u-gap-6px u-ai-center">
              <input type="checkbox" checked={value.allow_shorts} onChange={(e) => set({ allow_shorts: e.target.checked })} />{lbl("ALLOW SHORT OPTIONS (margin-checked)")}
            </label>
          </div>
          <div>
            {lbl("OVERRIDES — blank uses the F8 → F&O defaults; the run records the values it actually used")}
            <div className="config-form-grid">
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SHORT-OPTION MARGIN % OF UNDERLYING")}<input className="input" inputMode="decimal" value={value.short_option_margin_pct} onChange={(e) => set({ short_option_margin_pct: e.target.value })} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("FUTURES MARGIN % OF NOTIONAL")}<input className="input" inputMode="decimal" value={value.futures_margin_pct} onChange={(e) => set({ futures_margin_pct: e.target.value })} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("STOCK F&O: CLOSE N DAYS BEFORE EXPIRY")}<input className="input" inputMode="numeric" value={value.expiry_exit_days} onChange={(e) => set({ expiry_exit_days: e.target.value })} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("INDEX F&O: CLOSE N DAYS BEFORE EXPIRY (0 = settle on expiry day)")}<input className="input" inputMode="numeric" value={value.index_expiry_exit_days} onChange={(e) => set({ index_expiry_exit_days: e.target.value })} /></label>
              <label className="u-d-flex u-fd-column u-gap-3px">{lbl("OPTION BID-ASK SPREAD, TICKS (half paid per fill)")}<input className="input" data-testid="fno-spread-ticks" inputMode="numeric" value={value.option_spread_ticks} onChange={(e) => set({ option_spread_ticks: e.target.value })} /></label>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
