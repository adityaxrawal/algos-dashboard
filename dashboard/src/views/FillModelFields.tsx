import type { FillForm } from "./fillModel";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

/** Backtest fill realism: price, latency, spread, vol-scaled slippage, participation cap. */
export function FillModelFields({ value, onChange }: { value: FillForm; onChange: (v: FillForm) => void }) {
  const set = (patch: Partial<FillForm>) => onChange({ ...value, ...patch });
  return (
    <div data-testid="fill-fields">
      {lbl("FILL MODEL (defaults = next-bar open, no latency, no extra costs)")}
      <div className="config-form-grid">
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MARKET FILL PRICE")}
          <select className="input" data-testid="fill-price" value={value.fill_price}
            onChange={(e) => set({ fill_price: e.target.value as FillForm["fill_price"] })}>
            <option value="open">Next bar open</option>
            <option value="close">Next bar close</option>
          </select>
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("LATENCY (bars)")}
          <input className="input" data-testid="fill-latency" inputMode="numeric" value={value.latency_bars}
            onChange={(e) => set({ latency_bars: e.target.value })} />
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("SPREAD (bps, half paid per fill)")}
          <input className="input" inputMode="decimal" value={value.spread_bps} onChange={(e) => set({ spread_bps: e.target.value })} />
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("VOL-SCALED SLIPPAGE (× prior-bar range)")}
          <input className="input" inputMode="decimal" value={value.slippage_vol_mult} onChange={(e) => set({ slippage_vol_mult: e.target.value })} />
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MAX % OF BAR VOLUME (0 = off)")}
          <input className="input" inputMode="decimal" value={value.max_participation_pct} onChange={(e) => set({ max_participation_pct: e.target.value })} />
        </label>
      </div>
    </div>
  );
}
