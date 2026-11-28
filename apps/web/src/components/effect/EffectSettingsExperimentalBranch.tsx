"use client";

import dynamic from "next/dynamic";

const EffectSettingsExperimentalPage = dynamic(
  () =>
    import("./pages/EffectSettingsExperimentalPage").then(
      (module) => module.EffectSettingsExperimentalPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectSettingsExperimentalBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectSettingsExperimentalPage apiBaseUrl={apiBaseUrl} />;
}
