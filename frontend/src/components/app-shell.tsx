"use client";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { LogOut, Newspaper, Settings, Tv, type LucideIcon } from "lucide-react";
import { Suspense, type ReactNode } from "react";
import { HEADER_SLOT_ID, headerLinks, SETTINGS_HREF } from "@/lib/navigation";
import { logout } from "@/lib/session";
import { MobileNav } from "./mobile-nav";
import { ThemeToggle } from "./theme-toggle";
import { MoreMenu } from "./ui/more-menu";

const ICONS: Record<ReturnType<typeof headerLinks>[number]["key"], LucideIcon> = {
  lezen: Newspaper,
  teletekst: Tv,
  instellingen: Settings,
};

function HeaderNavLinks({ tab }: { tab: string | null }) {
  const pathname = usePathname();
  return (
    <nav className="app-nav" aria-label="Hoofdnavigatie">
      {headerLinks(pathname, tab).map(({ key, label, href, current }) => {
        const Icon = ICONS[key];
        return (
          <Link key={key} href={href} aria-current={current ? "page" : undefined}>
            <Icon size={16} aria-hidden="true" />
            {label}
          </Link>
        );
      })}
    </nav>
  );
}

/** Leest ?tab= zodat Teletekst en Lezen elk hun eigen actieve stand hebben (binnen <Suspense>). */
function HeaderNav() {
  return <HeaderNavLinks tab={useSearchParams().get("tab")} />;
}

/**
 * Rustige kop met navigatie, thema en gebruiker rond de paginainhoud. Op de
 * telefoon vervangt een vaste ondernavigatie de navigatie in de kop, staat
 * Instellingen als knop rechtsboven en zitten thema en uitloggen in het menu. Pagina's kunnen
 * kleine acties (zoeken, verversen) in de kop zetten via de plek HEADER_SLOT_ID. De ondernavigatie
 * zelf hangt via een portal direct onder <body>.
 */
export function AppShell({ userName, children }: { userName: string; children: ReactNode }) {
  const pathname = usePathname();
  const settingsActive = pathname === SETTINGS_HREF || pathname.startsWith(`${SETTINGS_HREF}/`);
  return (
    <div className="app-shell">
      <a className="skip-link" href="#inhoud">
        Naar de inhoud
      </a>
      <header className="app-header">
        <div className="app-header-inner">
          <Link className="app-brand" href="/" aria-label="Lezen, naar de startpagina">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/icons/icon.svg" alt="" width={28} height={28} />
            <span>Lezen</span>
          </Link>
          <Suspense fallback={<HeaderNavLinks tab={null} />}>
            <HeaderNav />
          </Suspense>
          <div className="app-header-tools">
            <ThemeToggle compact />
            <span className="app-user">{userName}</span>
            <button type="button" className="desk-secondary" onClick={() => void logout()}>
              <LogOut size={15} aria-hidden="true" /> Uitloggen
            </button>
          </div>
          <div className="app-header-slot" id={HEADER_SLOT_ID} />
          <Link
            className="app-settings-link icon-button"
            href={SETTINGS_HREF}
            aria-label="Instellingen"
            aria-current={settingsActive ? "page" : undefined}
          >
            <Settings size={20} aria-hidden="true" />
          </Link>
          <MoreMenu userName={userName} />
        </div>
      </header>
      <main id="inhoud" className="app-main" tabIndex={-1}>
        {children}
      </main>
      <Suspense fallback={null}>
        <MobileNav />
      </Suspense>
    </div>
  );
}
