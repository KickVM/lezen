"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { LogOut, Newspaper, Settings } from "lucide-react";
import { logout } from "@/lib/session";
import { ThemeToggle } from "./theme-toggle";
import type { ReactNode } from "react";

const LINKS = [
  { href: "/", label: "Lezen", Icon: Newspaper },
  { href: "/instellingen", label: "Instellingen", Icon: Settings },
] as const;

/** Rustige kop met navigatie, thema en gebruiker rond de paginainhoud. */
export function AppShell({ userName, children }: { userName: string; children: ReactNode }) {
  const pathname = usePathname();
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
          <nav className="app-nav" aria-label="Hoofdnavigatie">
            {LINKS.map(({ href, label, Icon }) => {
              const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
              return (
                <Link key={href} href={href} aria-current={active ? "page" : undefined}>
                  <Icon size={16} aria-hidden="true" />
                  {label}
                </Link>
              );
            })}
          </nav>
          <div className="app-header-tools">
            <ThemeToggle compact />
            <span className="app-user">{userName}</span>
            <button type="button" className="desk-secondary" onClick={() => void logout()}>
              <LogOut size={15} aria-hidden="true" /> Uitloggen
            </button>
          </div>
        </div>
      </header>
      <main id="inhoud" className="app-main" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
