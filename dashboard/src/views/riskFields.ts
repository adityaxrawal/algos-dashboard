/** Per-run / per-deployment risk limit fields the engine supports (server: RISK_FIELDS). */
export const RISK_FIELDS: { key: string; label: string }[] = [
  { key: "max_loss_per_day_inr", label: "MAX DAILY LOSS ₹" },
  { key: "max_loss_per_week_inr", label: "MAX WEEKLY LOSS ₹" },
  { key: "max_loss_per_trade_inr", label: "MAX LOSS / TRADE ₹" },
  { key: "max_positions", label: "MAX POSITIONS" },
  { key: "max_orders_per_day", label: "MAX ORDERS / DAY" },
  { key: "max_orders_per_min", label: "MAX ORDERS / MIN" },
];

/** Deployment-only settings the engine gate does not read (server: DEPLOYMENT_ONLY_RISK_FIELDS; backtests reject them). */
export const DEPLOYMENT_RISK_FIELDS: { key: string; label: string }[] = [
  ...RISK_FIELDS,
  { key: "max_loss_per_structure_inr", label: "MAX LOSS / F&O STRUCTURE ₹ (gauge)" },
];
