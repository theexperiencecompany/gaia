"use client";

import { ChatPage } from "@heygaia/effect-ui/pages/chat/ChatPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectChatPage({ apiBaseUrl }: { apiBaseUrl: string }) {
  // One props object per identity: EffectRoot remounts the root when `props`
  // changes, which would refetch the user and repick the suggestions.
  const props = useMemo(() => ({}), []);

  return (
    <EffectRoot component={ChatPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
