import type { Metadata } from "next";
import { AppShell } from "@/components/app-shell";
import { SettingsPageClient } from "@/components/settings-page-client";
import { ServiceUnavailable } from "@/components/service-unavailable";
import { requireUser } from "@/lib/auth";

export const metadata: Metadata = { title: "Instellingen" };
export const dynamic = "force-dynamic";

export default async function SettingsPage() {
  const user = await requireUser();
  if (!user) return <ServiceUnavailable />;
  return (
    <AppShell userName={user.name}>
      <SettingsPageClient name={user.name} email={user.email} />
    </AppShell>
  );
}
