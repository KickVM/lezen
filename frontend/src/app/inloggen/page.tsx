import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { LoginForm } from "@/components/login-form";
import { getCurrentUser, ssoAvailable } from "@/lib/auth";
import { ARTICLE_PARAM, afterLoginHref } from "@/lib/widget";

export const metadata: Metadata = { title: "Inloggen" };
export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function LoginPage({ searchParams }: Props) {
  const params = await searchParams;
  const value = params[ARTICLE_PARAM];
  const next = afterLoginHref(typeof value === "string" ? value : null);
  if (await getCurrentUser()) redirect(next);
  const reason = typeof params.sso === "string" ? params.sso : null;
  return (
    <LoginForm
      next={next}
      sso={await ssoAvailable()}
      ssoReason={reason}
      ssoWait={typeof params.wacht === "string" ? params.wacht : null}
      loggedOut={params.uitgelogd === "1"}
    />
  );
}
