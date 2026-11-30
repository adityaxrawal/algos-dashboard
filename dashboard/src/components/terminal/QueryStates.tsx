import { formatError } from "../../api/client";

/** Inline error card with retry — used by every /api/v1 query surface. */
export function ErrorCard({ err, onRetry }: { err: unknown; onRetry: () => void }) {
  return (
    <div className="mono neg" style={{ fontSize: "var(--fs-chrome)", display: "flex", gap: 10, alignItems: "center" }}>
      <span>ERROR: {formatError(err)}</span>
      <button className="btn btn-xs" onClick={onRetry}>RETRY</button>
    </div>
  );
}
