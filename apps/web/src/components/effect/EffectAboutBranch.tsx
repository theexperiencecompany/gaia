"use client";

import dynamic from "next/dynamic";

/** Loads the Effect UI chunk only when the ?effect=1 branch renders. */
const EffectAboutPage = dynamic(
  () =>
    import("./pages/EffectAboutPage").then((module) => module.EffectAboutPage),
  { ssr: false, loading: () => null },
);

export function EffectAboutBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  return <EffectAboutPage apiBaseUrl={apiBaseUrl} />;
}
