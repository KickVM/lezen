"use client";
import { useState } from "react";
import { Palette } from "lucide-react";
import { AccountSettings } from "./account-settings";
import { MailboxSettings } from "./mailbox-settings";
import { ReaderSettings } from "./reader-settings";
import { ReadingSettings } from "./reading-settings";
import { ThemeToggle } from "./theme-toggle";
import { WidgetSettings } from "./widget-settings";
import { PageHeader } from "./ui/page-header";

/** De instellingenpagina: kranten, mailboxen, weergave en account. */
export function SettingsPageClient({ name, email }: { name: string; email: string }) {
  // Een gewijzigde mailbox ververst meteen het bronnenoverzicht en het nieuwsbriefformulier.
  const [mailboxRevision, setMailboxRevision] = useState(0);
  return (
    <>
      <PageHeader title="Instellingen" description="Kranten, nieuwsbrieven, widget, weergave en je account." />
      <div className="settings-stack">
        <ReadingSettings refreshKey={mailboxRevision} />
        <MailboxSettings onChange={() => setMailboxRevision((value) => value + 1)} />
        <WidgetSettings />
        <section className="card settings-card" aria-labelledby="weergave-titel">
          <h2 id="weergave-titel">
            <Palette size={18} aria-hidden="true" /> Weergave
          </h2>
          <p className="muted">Kies licht, donker of volg de instelling van je apparaat.</p>
          <div>
            <ThemeToggle />
          </div>
          <h3 className="appearance-heading">Artikelen lezen</h3>
          <p className="muted">Tekstgrootte en letter van de artikeltekst, bewaard op dit apparaat.</p>
          <ReaderSettings />
        </section>
        <AccountSettings name={name} email={email} />
      </div>
    </>
  );
}
