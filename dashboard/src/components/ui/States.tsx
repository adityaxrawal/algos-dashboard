import type { ReactNode } from "react";

/** One loading indicator for every query surface (announced politely to screen readers). */
export function Loading({ label = "LOADING…" }: { label?: string }) {
  return (
    <div className="mono muted fs-chrome loading-note" role="status" aria-live="polite">
      {label}
    </div>
  );
}

/** One empty state: says what is missing and, when useful, what to do about it. */
export function Empty({ children }: { children: ReactNode }) {
  return <div className="mono muted fs-chrome empty-note">{children}</div>;
}
