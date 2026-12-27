import { useEffect, useRef, type ReactNode } from "react";

interface Props {
  open: boolean;
  onClose: () => void;
  labelledBy: string;
  children: ReactNode;
}

/**
 * Evidence overlay below 1280px, on the native modal <dialog>: a right-hand
 * drawer from 768px, a full-screen sheet below. The dialog traps focus and
 * makes the page inert; Escape closes it; focus returns to the element that
 * opened it (usually the answer row).
 */
export default function EvidenceSheet({ open, onClose, labelledBy, children }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      opener.current = document.activeElement as HTMLElement | null;
      dialog.showModal();
      // Start reading at the answer title rather than the first toolbar button.
      document.getElementById(labelledBy)?.focus();
    }
    if (!open && dialog.open) dialog.close();
  }, [open, labelledBy]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={labelledBy}
      className="evidence-sheet"
      onClose={() => {
        const target = opener.current;
        opener.current = null;
        if (target && document.contains(target)) target.focus();
        onClose();
      }}
      onClick={(e) => {
        // A click on the backdrop lands on the dialog element itself.
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="h-full overflow-y-auto overscroll-contain">{open && children}</div>
    </dialog>
  );
}
