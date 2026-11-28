"use client";

import dynamic from "next/dynamic";
import { RedirectType, redirect } from "next/navigation";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { DEFAULT_SECTION } from "@/features/settings/config/sectionKeys";
import { isSettingsSectionAllowed } from "@/features/settings/config/settingsConfig";

const EffectSettingsMembersPage = dynamic(
  () =>
    import("./pages/EffectSettingsMembersPage").then(
      (module) => module.EffectSettingsMembersPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectSettingsMembersBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  // `SettingsSectionClient` gates this admin-only section on the client; the
  // Effect branch keeps the same redirect instead of painting a 403 page.
  const { userId, role } = useCurrentUser();
  if (userId !== "" && !isSettingsSectionAllowed("members", role)) {
    redirect(`/settings/${DEFAULT_SECTION}`, RedirectType.replace);
  }

  return <EffectSettingsMembersPage apiBaseUrl={apiBaseUrl} />;
}
