import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { ReadingWorkspace } from "@/components/reading-workspace";
import { requireUser } from "@/lib/auth";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const user = await requireUser();
  return (
    <AppShell userName={user.name}>
      <Suspense fallback={<p className="muted" role="status">Laden…</p>}>
        <ReadingWorkspace />
      </Suspense>
    </AppShell>
  );
}
