"use client";

import dynamic from "next/dynamic";

const EffectOnboardingPage = dynamic(
  () =>
    import("./pages/EffectOnboardingPage").then(
      (module) => module.EffectOnboardingPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectOnboardingBranch({
  apiBaseUrl,
}: {
  readonly apiBaseUrl: string;
}) {
  return <EffectOnboardingPage apiBaseUrl={apiBaseUrl} />;
}
