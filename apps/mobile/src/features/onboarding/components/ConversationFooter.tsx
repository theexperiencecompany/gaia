import { type ReactNode, useContext, useLayoutEffect } from "react";
import { FooterContext } from "../thread-context";

interface ConversationFooterProps {
  /** A different one leaves as this one arrives. */
  id: string;
  children: ReactNode;
}

/** What floats at the end of the conversation while this is part of it. */
export function ConversationFooter({ id, children }: ConversationFooterProps) {
  const footer = useContext(FooterContext);
  if (!footer)
    throw new Error("A ConversationFooter belongs in a Conversation");
  const { show, hide } = footer;
  // Before the thread looks at what changed, so it knows why.
  useLayoutEffect(() => show(id, children), [id, children, show]);
  useLayoutEffect(() => () => hide(id), [id, hide]);
  return null;
}
