import type { ReactNode } from "react";

export type PanelTone = "default" | "live" | "warn" | "neg";

interface PanelProps {
  title: ReactNode;
  right?: ReactNode;
  tone?: PanelTone;
  /** No body padding (tables, charts that fill the panel). */
  flush?: boolean;
  className?: string;
  "aria-label"?: string;
  children: ReactNode;
}

/** The one panel: amber uppercase header + body. `tone` colours the border (LIVE = red, WARN = amber). */
export function Panel({ title, right, tone = "default", flush = false, className = "", children, ...rest }: PanelProps) {
  return (
    <div aria-label={rest["aria-label"]} className={`panel${tone !== "default" ? ` panel-${tone}` : ""}${className ? ` ${className}` : ""}`}>
      <div className="panel-head">
        <span>{title}</span>
        {right}
      </div>
      {flush ? children : <div className="panel-body">{children}</div>}
    </div>
  );
}
