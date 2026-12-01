import type { ReactNode } from "react";

export type BadgeTone = "default" | "pos" | "neg" | "amber" | "cyan" | "muted" | "paper" | "live";

export function Badge({ tone = "default", title, children }: { tone?: BadgeTone; title?: string; children: ReactNode }) {
  return (
    <span className={`badge${tone !== "default" ? ` badge-${tone}` : ""}`} title={title}>
      {children}
    </span>
  );
}
