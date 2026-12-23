"use client";
import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

/**
 * Toegankelijke modale dialoog op het native <dialog>-element: focus blijft
 * binnen de dialoog, Escape en een klik buiten de dialoog sluiten, en de
 * focus keert terug naar de knop die de dialoog opende.
 */
export function Dialog({
  title,
  close,
  busy = false,
  className = "",
  footer,
  headerExtra,
  children,
}: {
  title: string;
  close: () => void;
  /** Tijdens een lopende actie kan de dialoog niet worden gesloten. */
  busy?: boolean;
  className?: string;
  /** Vaste balk onderaan (op de telefoon bereikbaar met de duim), bijvoorbeeld een terugknop. */
  footer?: ReactNode;
  /** Extra inhoud onderaan de vaste kop, bijvoorbeeld een voortgangsbalk. */
  headerExtra?: ReactNode;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = overflow;
      if (dialog.open) dialog.close();
    };
  }, []);

  return (
    <dialog
      ref={ref}
      className={`invoice-dialog ${className}`.trim()}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) close();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget && !busy) close();
      }}
    >
      <header>
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="icon-button" aria-label="Sluiten" disabled={busy} onClick={close}>
          <X size={18} aria-hidden="true" />
        </button>
        {headerExtra}
      </header>
      <div className="invoice-dialog-body">{children}</div>
      {footer && <footer className="invoice-dialog-footer">{footer}</footer>}
    </dialog>
  );
}
