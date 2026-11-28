"use client";

import dynamic from "next/dynamic";

const EffectChatPage = dynamic(
  () =>
    import("./pages/EffectChatPage").then((module) => module.EffectChatPage),
  { ssr: false, loading: () => null },
);

export function EffectChatBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  return <EffectChatPage apiBaseUrl={apiBaseUrl} />;
}
