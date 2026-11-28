"use client";

import { ConversationPage } from "@heygaia/effect-ui/pages/chat/ConversationPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter for `/c/[id]`: the page component is a function, so it is
 * imported inside the client bundle rather than passed from the server. */
export function EffectChatConversationPage({
  id,
  apiBaseUrl,
}: {
  id: string;
  apiBaseUrl: string;
}) {
  // EffectRoot remounts when props change; the id identifies the route and the
  // base URL is a build constant, so both are stable for one page instance.
  const props = useMemo(() => ({ id, apiBaseUrl }), [id, apiBaseUrl]);

  return (
    <EffectRoot
      component={ConversationPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
