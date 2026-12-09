import { useEffect, useRef, type CSSProperties, type ReactNode } from "react";

interface ModalDialogProps {
  ariaLabel: string;
  onClose: () => void;
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
}

/**
 * Native `<dialog>` modal. The browser supplies focus trapping, the backdrop and Escape
 * (via the `cancel` event). Mount it only while the modal should be open; it opens on mount
 * and hands focus back to whatever opened it on unmount.
 */
export function ModalDialog({ ariaLabel, onClose, className = "", style, children }: ModalDialogProps) {
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!dialog.open) dialog.showModal();
    return () => opener?.focus();
  }, []);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    // Escape: stop the browser closing the element itself; the owner unmounts us via onClose.
    const onCancel = (e: Event) => {
      e.preventDefault();
      onClose();
    };
    // A click whose target is the <dialog> itself, outside its box, landed on the ::backdrop.
    const onBackdropClick = (e: MouseEvent) => {
      if (e.target !== dialog) return;
      const r = dialog.getBoundingClientRect();
      const inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
      if (!inside) onClose();
    };
    dialog.addEventListener("cancel", onCancel);
    dialog.addEventListener("click", onBackdropClick);
    return () => {
      dialog.removeEventListener("cancel", onCancel);
      dialog.removeEventListener("click", onBackdropClick);
    };
  }, [onClose]);

  return (
    <dialog ref={ref} className={`modal-box modal-dialog ${className}`} style={style} aria-label={ariaLabel}>
      {children}
    </dialog>
  );
}
