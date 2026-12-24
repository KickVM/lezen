"use client";
import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Check, LogOut, MoreHorizontal, Settings } from "lucide-react";
import { SETTINGS_HREF, viewHref } from "@/lib/navigation";
import { logout } from "@/lib/session";
import { ThemeToggle } from "../theme-toggle";

/** Menu voor op de telefoon: Instellingen, thema en uitloggen. Op een computer staan die in de kop. */
export function MoreMenu({ userName }: { userName?: string }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const pathname = usePathname();
  const settingsActive = pathname === SETTINGS_HREF || pathname.startsWith(`${SETTINGS_HREF}/`);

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
    <div className="more-menu" ref={root}>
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
          {userName && <p className="more-menu-user">Ingelogd als {userName}</p>}
          <Link
            href={SETTINGS_HREF}
            aria-current={settingsActive ? "page" : undefined}
            onClick={() => setOpen(false)}
          >
            <Settings size={16} aria-hidden="true" /> Instellingen
          </Link>
          <Link href={viewHref("read")} onClick={() => setOpen(false)}>
            <Check size={16} aria-hidden="true" /> Gelezen
          </Link>
          <ThemeToggle />
          <hr />
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              void logout().then((done) => {
                if (!done) setBusy(false);
              });
            }}
          >
            <LogOut size={16} aria-hidden="true" /> Uitloggen
          </button>
        </div>
      )}
    </div>
  );
}
