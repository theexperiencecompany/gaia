import type { Metadata } from "next";

import { EffectMailBranch } from "@/components/effect/EffectMailBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import MailsPage from "@/features/mail/components/MailsPage";

export const metadata: Metadata = {
  title: "Mail",
};

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function Page({
  searchParams,
}: Readonly<{
  searchParams: Promise<{ effect?: string }>;
}>) {
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return <EffectMailBranch apiBaseUrl={API_BASE_URL} />;
  }

  return <MailsPage />;
}
