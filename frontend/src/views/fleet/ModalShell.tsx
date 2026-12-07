import { useEffect, type ReactNode } from "react";

interface ModalShellProps {
  title: ReactNode;
  ariaLabel: string;
  onClose: () => void;
  boxClassName?: string;
  headClassName?: string;
  bodyClassName?: string;
  children: ReactNode;
}

/** Shared modal backdrop + Escape-to-close + panel-head shell for fleet dialogs. */
export function ModalShell({
  title,
  ariaLabel,
  onClose,
  boxClassName = "u-mw-480px",
  headClassName = "",
  bodyClassName = "stack",
  children,
}: ModalShellProps) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className={`modal-box ${boxClassName}`} role="dialog" aria-modal="true" aria-label={ariaLabel}>
        <div className={`panel-head ${headClassName}`}>
          <span>{title}</span>
        </div>
        <div className={`panel-body ${bodyClassName}`}>{children}</div>
      </div>
    </div>
  );
}
