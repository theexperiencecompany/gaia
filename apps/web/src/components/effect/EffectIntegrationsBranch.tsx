"use client";

import dynamic from "next/dynamic";

const EffectIntegrationsPage = dynamic(
  () =>
    import("./pages/EffectIntegrationsPage").then(
      (module) => module.EffectIntegrationsPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectIntegrationsBranch({
  apiBaseUrl,
}: {
  readonly apiBaseUrl: string;
}) {
  return <EffectIntegrationsPage apiBaseUrl={apiBaseUrl} />;
}
