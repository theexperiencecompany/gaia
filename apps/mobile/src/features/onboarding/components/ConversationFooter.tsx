import { type ReactNode, useLayoutEffect } from "react";
import { useFooterPlace } from "../hooks/useFooterPlace";

interface ConversationFooterProps {
  /** A different one leaves as this one arrives. */
  id: string;
  children: ReactNode;
}

/** What floats at the end of the conversation while this is part of it. */
export function ConversationFooter({ id, children }: ConversationFooterProps) {
  const { show, hide } = useFooterPlace();
  // Before the thread looks at what changed, so it knows why.
  useLayoutEffect(() => show(id, children), [id, children, show]);
  useLayoutEffect(() => () => hide(id), [id, hide]);
  return null;
}
