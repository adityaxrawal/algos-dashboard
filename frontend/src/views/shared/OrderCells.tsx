/** Shared core table cells for an order row (symbol, side, filled/qty, state). */
export function OrderCoreCells({
  symbol,
  side,
  filledQty,
  qty,
  state,
}: {
  symbol: string;
  side: string;
  filledQty: number | string;
  qty: number | string;
  state: string;
}) {
  return (
    <>
      <td className="mono">{symbol}</td>
      <td className={`mono ${side === "BUY" ? "pos" : "neg"}`}>{side}</td>
      <td className="mono r">{filledQty}/{qty}</td>
      <td className="mono">{state}</td>
    </>
  );
}
