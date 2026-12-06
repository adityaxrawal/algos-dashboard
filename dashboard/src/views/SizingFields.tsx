import { SIZING_MODES, type SizingForm, type SizingMode } from "./sizingTypes";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

/** Position-sizing picker: mode, its value, per-position cap and (vol target only) lookback. */
export function SizingFields({ value, onChange }: { value: SizingForm; onChange: (v: SizingForm) => void }) {
  const mode = SIZING_MODES.find((m) => m.id === value.mode) ?? SIZING_MODES[0];
  return (
    <div data-testid="sizing-fields">
      {lbl("POSITION SIZING (what ctx.size() returns to the strategy)")}
      <div className="config-form-grid">
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MODE")}
          <select className="input" data-testid="sizing-mode" value={value.mode}
            onChange={(e) => onChange({ ...value, mode: e.target.value as SizingMode })}>
            {SIZING_MODES.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select>
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl(mode.valueLabel)}
          <input className="input" data-testid="sizing-value" inputMode="decimal" value={value.value}
            onChange={(e) => onChange({ ...value, value: e.target.value })} />
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MAX POSITION % OF EQUITY")}
          <input className="input" data-testid="sizing-cap" inputMode="decimal" value={value.max_position_pct}
            onChange={(e) => onChange({ ...value, max_position_pct: e.target.value })} />
        </label>
        {value.mode === "vol_target" && (
          <label className="u-d-flex u-fd-column u-gap-3px">{lbl("VOL LOOKBACK (days)")}
            <input className="input" inputMode="numeric" value={value.vol_lookback}
              onChange={(e) => onChange({ ...value, vol_lookback: e.target.value })} />
          </label>
        )}
      </div>
      <div className="muted u-fs-micro u-mt-4px">{mode.hint}</div>
    </div>
  );
}
