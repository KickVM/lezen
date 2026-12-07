import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { LoginForm } from "@/components/login-form";
import { getCurrentUser } from "@/lib/auth";
import { ARTICLE_PARAM, afterLoginHref } from "@/lib/widget";

export const metadata: Metadata = { title: "Inloggen" };
export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function LoginPage({ searchParams }: Props) {
  const value = (await searchParams)[ARTICLE_PARAM];
  const next = afterLoginHref(typeof value === "string" ? value : null);
  if (await getCurrentUser()) redirect(next);
  return <LoginForm next={next} />;
}
