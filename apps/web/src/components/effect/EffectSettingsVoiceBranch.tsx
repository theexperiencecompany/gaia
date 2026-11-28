"use client";

import dynamic from "next/dynamic";

const EffectSettingsVoicePage = dynamic(
  () =>
    import("./pages/EffectSettingsVoicePage").then(
      (module) => module.EffectSettingsVoicePage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectSettingsVoiceBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectSettingsVoicePage apiBaseUrl={apiBaseUrl} />;
}
