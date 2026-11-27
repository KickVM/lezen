"use client";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { BookmarkPlus, Check, Clock, Newspaper, Settings, Sparkles, type LucideIcon } from "lucide-react";
import { activeNavId, navItems, type NavId } from "@/lib/navigation";

const ICONS: Record<NavId, LucideIcon> = {
  foryou: Sparkles,
  latest: Clock,
  sources: Newspaper,
  saved: BookmarkPlus,
  read: Check,
  instellingen: Settings,
};

/**
 * Vaste ondernavigatie voor de telefoon (zichtbaar tot 720 px breed): alle
 * hoofdweergaven binnen duimbereik, met ruimte voor de home-indicator.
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
            replace={pathname === "/" && id !== "instellingen"}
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
