/**
 * Backtest form parameters after the strategy schema loads (BUG-7).
 * Parameters cloned from an earlier run (`pending`) win over the schema defaults and any `?preset=`; keys the
 * cloned run does not have (added to the strategy since) fall back to the defaults, so the form is always complete.
 */
export function resolveParams(
  defaults: Record<string, unknown>,
  preset: Record<string, unknown> | undefined,
  pending: Record<string, unknown> | null,
): Record<string, unknown> {
  if (pending) return { ...defaults, ...pending };
  return { ...defaults, ...(preset ?? {}) };
}
