/** Universe + liquidity types and defaults shared by API contracts and form views. */

export interface UniversePayload {
  name: string | null;
  min_adv_inr: number;
  min_price: number;
  adv_window: number;
}

export interface UniverseForm {
  name: string | null;
  min_adv_inr: string;
  min_price: string;
  adv_window: string;
}

export const DEFAULT_UNIVERSE: UniverseForm = {
  name: null,
  min_adv_inr: "0",
  min_price: "0",
  adv_window: "20",
};
