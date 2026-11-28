"use client";

import dynamic from "next/dynamic";

const EffectSettingsLinkedAccountsPage = dynamic(
  () =>
    import("./pages/EffectSettingsLinkedAccountsPage").then(
      (module) => module.EffectSettingsLinkedAccountsPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectSettingsLinkedAccountsBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectSettingsLinkedAccountsPage apiBaseUrl={apiBaseUrl} />;
}
