"use client";

import dynamic from "next/dynamic";

const EffectSettingsPreferencesPage = dynamic(
  () =>
    import("./pages/EffectSettingsPreferencesPage").then(
      (module) => module.EffectSettingsPreferencesPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectSettingsPreferencesBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectSettingsPreferencesPage apiBaseUrl={apiBaseUrl} />;
}
