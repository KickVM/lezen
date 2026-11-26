"use client";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { LogOut, MoreHorizontal, Settings } from "lucide-react";
import { logout } from "@/lib/session";
import { ThemeToggle } from "../theme-toggle";

/** Menu voor op de telefoon: instellingen, thema en uitloggen. Op een computer staan die in de kop. */
export function MoreMenu({ page = "lezen" }: { page?: string }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        root.current?.querySelector<HTMLButtonElement>("[aria-haspopup]")?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div className="more-menu" ref={root} data-page={page}>
      <button
        type="button"
        className="desk-secondary"
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label="Meer opties"
        onClick={() => setOpen((value) => !value)}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="more-menu-panel" id={panelId}>
          <Link href="/instellingen" onClick={() => setOpen(false)}>
            <Settings size={16} aria-hidden="true" /> Instellingen
          </Link>
          <hr />
          <ThemeToggle />
          <hr />
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              void logout();
            }}
          >
            <LogOut size={16} aria-hidden="true" /> Uitloggen
          </button>
        </div>
      )}
    </div>
  );
}
