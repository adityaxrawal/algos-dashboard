import { useQuery } from "@tanstack/react-query";
import { v1 } from "../api/v1";
import type { UniverseForm } from "./universeTypes";

const lbl = (t: string) => <span className="muted mono fs-micro">{t}</span>;

/** Tradable-universe controls: a stored point-in-time index and/or liquidity floors, plus the daily-volume rebase. */
export function UniverseFields(
  { value, onChange, adjustVolume, onAdjustVolume }:
  { value: UniverseForm; onChange: (v: UniverseForm) => void; adjustVolume: boolean; onAdjustVolume: (b: boolean) => void },
) {
  const listQ = useQuery({ queryKey: ["v1", "universes"], queryFn: v1.universes });
  const set = (patch: Partial<UniverseForm>) => onChange({ ...value, ...patch });
  return (
    <div data-testid="universe-fields">
      {lbl("TRADABLE UNIVERSE (survivorship & liquidity — evaluated weekly from prior data only)")}
      <div className="config-form-grid">
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("POINT-IN-TIME INDEX")}
          <select className="select" data-testid="universe-name" value={value.name ?? ""} onChange={(e) => set({ name: e.target.value || null })}>
            <option value="">None — every symbol above is tradable</option>
            {(listQ.data?.items ?? []).map((u) => <option key={u.name} value={u.name}>{u.name} ({u.n_symbols} symbols)</option>)}
          </select>
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MIN AVG TURNOVER ₹ / DAY (0 = off)")}
          <input className="input" data-testid="universe-adv" inputMode="decimal" value={value.min_adv_inr} onChange={(e) => set({ min_adv_inr: e.target.value })} />
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("MIN PRICE ₹ (0 = off)")}
          <input className="input" inputMode="decimal" value={value.min_price} onChange={(e) => set({ min_price: e.target.value })} />
        </label>
        <label className="u-d-flex u-fd-column u-gap-3px">{lbl("LIQUIDITY WINDOW (days)")}
          <input className="input" inputMode="numeric" value={value.adv_window} onChange={(e) => set({ adv_window: e.target.value })} />
        </label>
        <label className="u-d-flex u-fd-row u-gap-6px u-ai-center" title="Dhan daily volume is raw across splits/bonuses; this re-bases it using recorded corporate actions (F6).">
          <input type="checkbox" data-testid="adjust-volume" checked={adjustVolume} onChange={(e) => onAdjustVolume(e.target.checked)} />
          {lbl("RE-BASE DAILY VOLUME FOR SPLITS/BONUSES")}
        </label>
      </div>
    </div>
  );
}
