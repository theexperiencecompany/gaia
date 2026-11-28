"use client";

import dynamic from "next/dynamic";

const EffectSettingsUsagePage = dynamic(
  () =>
    import("./pages/EffectSettingsUsagePage").then(
      (module) => module.EffectSettingsUsagePage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectSettingsUsageBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectSettingsUsagePage apiBaseUrl={apiBaseUrl} />;
}
