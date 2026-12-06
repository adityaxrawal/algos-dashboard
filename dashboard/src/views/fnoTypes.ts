/** F&O types, defaults, and symbol-kind helper shared by API contracts, forms, and views. */

export interface FnoUnderlying {
  symbol: string;
  security_id: string;
  kind: "index" | "stock";
}

export interface FnoPayload {
  underlyings: FnoUnderlying[];
  options: boolean;
  futures: boolean;
  expiry_kind: "weekly" | "monthly";
  expiry_code: number;
  offsets: number;
  types: ("CE" | "PE")[];
  interval: number;
  allow_shorts: boolean;
  short_option_margin_pct?: number;
  futures_margin_pct?: number;
  expiry_exit_days?: number;
  index_expiry_exit_days?: number;
  option_spread_ticks?: number;
}

/** Strings while typing; blank margin/exit fields mean "use the Settings default". Margins are entered as percent. */
export interface FnoForm {
  enabled: boolean;
  underlyings: FnoUnderlying[];
  options: boolean;
  futures: boolean;
  expiry_kind: "weekly" | "monthly";
  expiry_code: string;
  offsets: string;
  types: ("CE" | "PE")[];
  interval: string;
  allow_shorts: boolean;
  short_option_margin_pct: string;
  futures_margin_pct: string;
  expiry_exit_days: string;
  index_expiry_exit_days: string;
  option_spread_ticks: string;
}

export const DEFAULT_FNO: FnoForm = {
  enabled: false,
  underlyings: [],
  options: true,
  futures: false,
  expiry_kind: "weekly",
  expiry_code: "1",
  offsets: "3",
  types: ["CE", "PE"],
  interval: "5",
  allow_shorts: true,
  short_option_margin_pct: "",
  futures_margin_pct: "",
  expiry_exit_days: "",
  index_expiry_exit_days: "",
  option_spread_ticks: "",
};

const INDEXES = new Set(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"]);

export const defaultKind = (symbol: string): "index" | "stock" =>
  INDEXES.has(symbol.trim().toUpperCase()) ? "index" : "stock";
