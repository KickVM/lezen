import { Suspense } from "react";
import { AppShell } from "@/components/app-shell";
import { ReadingWorkspace } from "@/components/reading-workspace";
import { ServiceUnavailable } from "@/components/service-unavailable";
import { requireUser } from "@/lib/auth";
import { ARTICLE_PARAM, loginHref } from "@/lib/widget";

export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function HomePage({ searchParams }: Props) {
  // Een link uit de widget (/?artikel=<id>) opent na het inloggen alsnog het artikel.
  const article = (await searchParams)[ARTICLE_PARAM];
  const user = await requireUser(loginHref(typeof article === "string" ? article : null));
  if (!user) return <ServiceUnavailable />;
  return (
    <AppShell userName={user.name}>
      <Suspense fallback={<p className="muted" role="status">Laden…</p>}>
        <ReadingWorkspace />
      </Suspense>
    </AppShell>
  );
}
