"use client";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { BookmarkPlus, Check, Clock, Newspaper, Sparkles, Tv, type LucideIcon } from "lucide-react";
import type { ReadingView } from "@/lib/reading";
import { activeNavId, navItems } from "@/lib/navigation";

const ICONS: Record<ReadingView, LucideIcon> = {
  foryou: Sparkles,
  teletext: Tv,
  latest: Clock,
  sources: Newspaper,
  saved: BookmarkPlus,
  read: Check,
};

/**
 * Vaste ondernavigatie voor de telefoon (zichtbaar tot 720 px breed): de zes leesweergaven
 * binnen duimbereik, met ruimte voor de home-indicator. Instellingen staat als knop in de kop.
 * Op een computer staat dezelfde navigatie in de kop en de weergavebalk.
 */
export function MobileNav() {
  const pathname = usePathname();
  const tab = useSearchParams().get("tab");
  const active = activeNavId(pathname, tab);
  return (
    <nav className="mobile-nav" aria-label="Hoofdnavigatie telefoon">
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
    </nav>
  );
}
