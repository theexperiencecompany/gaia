"use client";

import dynamic from "next/dynamic";

const EffectChatPage = dynamic(
  () =>
    import("./pages/EffectChatPage").then((module) => module.EffectChatPage),
  { ssr: false, loading: () => null },
);

const EffectChatConversationPage = dynamic(
  () =>
    import("./pages/EffectChatConversationPage").then(
      (module) => module.EffectChatConversationPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectChatBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  return <EffectChatPage apiBaseUrl={apiBaseUrl} />;
}

export function EffectChatConversationBranch({
  id,
  apiBaseUrl,
}: {
  id: string;
  apiBaseUrl: string;
}) {
  return <EffectChatConversationPage id={id} apiBaseUrl={apiBaseUrl} />;
}
