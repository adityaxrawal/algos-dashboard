/** Heartbeats arrive every 15 s; > 45 s of silence = dead (RT-01). Amber from 20 s. */
export function streamAgeLevel(ageS: number | null, connected: boolean): "ok" | "warn" | "bad" | "off" {
  if (!connected || ageS === null) return "off";
  if (ageS > 45) return "bad";
  if (ageS > 20) return "warn";
  return "ok";
}
