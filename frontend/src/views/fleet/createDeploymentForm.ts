import type { InstrumentV1, v1 } from "../../api/v1";
import { toFnoPayload } from "../fno";
import type { FnoForm } from "../fnoTypes";
import { fnoDeployError } from "../fnoValidation";
import { sizingError, toPayload } from "../sizing";
import type { SizingForm } from "../sizingTypes";

export function deploymentFormError(args: {
  strategyId: string;
  picked: InstrumentV1[];
  universeName: string;
  capital: string;
  sizing: SizingForm;
  fno: FnoForm;
}): string | null {
  if (!args.strategyId) return "Select a strategy";
  if (args.picked.length === 0 && !args.universeName) return "Pick at least one instrument (or select a universe)";
  if (!(Number(args.capital) > 0)) return "Capital must be > 0";
  return sizingError(args.sizing) ?? fnoDeployError(args.fno, args.picked.map((p) => p.symbol));
}

const ALL_TIMEFRAMES = ["1m", "5m", "15m", "25m", "60m", "daily"];

/** M31.3: the deployment's timeframe — one of the plugin's, its only one by default, else 5m (as the server does). */
export function timeframeChoice(pluginTfs: string[] | undefined, picked: string): { options: string[]; value: string } {
  const options = pluginTfs && pluginTfs.length ? pluginTfs : ALL_TIMEFRAMES;
  if (options.includes(picked)) return { options, value: picked };
  return { options, value: options.length === 1 ? options[0] : options.includes("5m") ? "5m" : options[0] };
}

export function buildDeploymentBody(args: {
  strategyId: string;
  mode: "paper" | "live";
  params: Record<string, unknown>;
  picked: InstrumentV1[];
  universeName: string;
  capital: string;
  risk: Record<string, string>;
  sizing: SizingForm;
  fno: FnoForm;
  allowOvernight: boolean;
  session: Record<string, string>;
  sourceRunId?: string;
  timeframe?: string;
}): Parameters<typeof v1.createDeployment>[0] {
  const riskNum: Record<string, number> = {};
  for (const [k, v] of Object.entries(args.risk)) if (v !== "") riskNum[k] = Number(v);
  const sess = Object.fromEntries(Object.entries(args.session).filter(([, v]) => v));
  return {
    strategy_id: args.strategyId,
    mode: args.mode,
    params: args.params,
    ...(args.picked.length ? { instrument_ids: args.picked.map((p) => p.instrument_id) } : { universe: args.universeName }),
    capital: args.capital,
    risk: riskNum,
    sizing: toPayload(args.sizing),
    ...(args.fno.enabled ? { fno: toFnoPayload(args.fno) } : {}),
    allow_overnight: args.allowOvernight,
    ...(Object.keys(sess).length ? { session: sess } : {}),
    ...(args.sourceRunId ? { source_run_id: args.sourceRunId } : {}),
    ...(args.timeframe ? { timeframe: args.timeframe } : {}),
  } as Parameters<typeof v1.createDeployment>[0];
}
