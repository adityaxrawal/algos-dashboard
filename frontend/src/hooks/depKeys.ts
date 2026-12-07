/** Query keys shared by the pages and the RT-01 stream so frames patch exactly what is on screen. */
export const depKeys = {
  list: ["v1", "deployments"] as const,
  positions: (id: string) => ["v1", "dep", id, "positions"] as const,
  pnl: (id: string) => ["v1", "dep", id, "pnl"] as const,
  orders: (id: string) => ["v1", "dep", id, "orders"] as const,
  logs: (id: string) => ["v1", "dep", id, "logs"] as const,
  risk: ["v1", "risk"] as const,
  riskDaily: ["v1", "risk", "daily"] as const,
};
