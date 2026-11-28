"use client";

import dynamic from "next/dynamic";

const EffectMailPage = dynamic(
  () =>
    import("./pages/EffectMailPage").then((module) => module.EffectMailPage),
  { ssr: false, loading: () => null },
);

export function EffectMailBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  return <EffectMailPage apiBaseUrl={apiBaseUrl} />;
}
