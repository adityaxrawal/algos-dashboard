import type { ReactNode } from "react";

export type Span = 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12;

/** 12-column hierarchical grid; nest another <HGrid> inside an <HCell> for the sub-hierarchy. Collapses to one column on narrow screens. */
export function HGrid({ children, className = "", ...rest }: { children: ReactNode; className?: string; "data-testid"?: string }) {
  return <div className={`hgrid${className ? ` ${className}` : ""}`} data-testid={rest["data-testid"]}>{children}</div>;
}

/** One grid cell: `span` columns wide, optionally `rows` rows tall. Holds a panel, a stack of panels, or a nested grid. */
export function HCell({ span = 12, rows, children, className = "" }: { span?: Span; rows?: 2 | 3; children: ReactNode; className?: string }) {
  return <div className={`hg-cell hg-c${span}${rows ? ` hg-r${rows}` : ""}${className ? ` ${className}` : ""}`}>{children}</div>;
}
