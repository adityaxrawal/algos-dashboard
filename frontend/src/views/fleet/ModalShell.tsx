import type { ReactNode } from "react";
import { ModalDialog } from "../../components/ui/ModalDialog";

interface ModalShellProps {
  title: ReactNode;
  ariaLabel: string;
  onClose: () => void;
  boxClassName?: string;
  headClassName?: string;
  bodyClassName?: string;
  children: ReactNode;
}

/** Shared native-dialog modal (backdrop, Escape-to-close) + panel-head shell for fleet dialogs. */
export function ModalShell({
  title,
  ariaLabel,
  onClose,
  boxClassName = "u-mw-480px",
  headClassName = "",
  bodyClassName = "stack",
  children,
}: ModalShellProps) {
  return (
    <ModalDialog ariaLabel={ariaLabel} onClose={onClose} className={boxClassName}>
      <div className={`panel-head ${headClassName}`}>
        <span>{title}</span>
      </div>
      <div className={`panel-body ${bodyClassName}`}>{children}</div>
    </ModalDialog>
  );
}
