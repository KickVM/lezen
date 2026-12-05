"use client";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { BookmarkPlus, Clock, Newspaper, Sparkles, Trophy, Tv, type LucideIcon } from "lucide-react";
import type { ReadingView } from "@/lib/reading";
import { activeNavId, navItems, navShouldHide } from "@/lib/navigation";

const ICONS: Record<Exclude<ReadingView, "read">, LucideIcon> = {
  foryou: Sparkles,
  teletext: Tv,
  latest: Clock,
  sources: Newspaper,
  saved: BookmarkPlus,
  sport: Trophy,
};

/** Verbergt de balk zolang het schermtoetsenbord open is of de pagina is ingezoomd (visualViewport). */
function useHiddenForKeyboard(): boolean {
  const [hidden, setHidden] = useState(false);
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const update = () =>
      setHidden(navShouldHide({ innerHeight: window.innerHeight, height: viewport.height, scale: viewport.scale }));
    // iOS zet visualViewport.offsetTop na het sluiten van het toetsenbord niet altijd terug;
    // een scroll naar de huidige positie zet vaste elementen weer op hun plek.
    const settle = () => setTimeout(() => {
      update();
      if (viewport.offsetTop > 0 && viewport.scale <= 1.05) window.scrollTo(window.scrollX, window.scrollY);
    }, 120);
    viewport.addEventListener("resize", update);
    document.addEventListener("focusout", settle);
    update();
    return () => {
      viewport.removeEventListener("resize", update);
      document.removeEventListener("focusout", settle);
    };
  }, []);
  return hidden;
}

/**
 * Vaste ondernavigatie voor de telefoon (zichtbaar tot 720 px breed): de zes leesweergaven
 * binnen duimbereik, met ruimte voor de home-indicator. Instellingen staat als knop in de kop.
 * Op een computer staat dezelfde navigatie in de kop en de weergavebalk.
 *
 * De balk hangt via een portal direct onder <body>: geen voorouder met transform, filter,
 * contain of een eigen scrollcontainer kan position: fixed dan van het viewport losmaken.
 */
export function MobileNav() {
  const pathname = usePathname();
  const tab = useSearchParams().get("tab");
  const active = activeNavId(pathname, tab);
  const hidden = useHiddenForKeyboard();
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  if (!mounted) return null;
  return createPortal(
    <nav className="mobile-nav" aria-label="Hoofdnavigatie telefoon" data-hidden={hidden || undefined}>
      {navItems().map(({ id, label, href }) => {
        const Icon = ICONS[id];
        return (
          <Link
            key={id}
            href={href}
            replace={pathname === "/"}
            aria-current={active === id ? "page" : undefined}
          >
            <Icon size={22} aria-hidden="true" />
            <span>{label}</span>
          </Link>
        );
      })}
    </nav>,
    document.body,
  );
}
