"use client";

import ApprovalRequestSection from "@/features/chat/components/bubbles/bot/ApprovalRequestSection";
import EmailComposeCard from "@/features/mail/components/EmailComposeCard";
import type { ActionItem } from "./fixtures";
import { ReconnectCard } from "./ReconnectCard";

interface ActionItemBodyProps {
  item: ActionItem;
}

/** The real card for an item: the compose card, the chat approval card, or a reconnect prompt. */
export function ActionItemBody({ item }: ActionItemBodyProps) {
  switch (item.kind) {
    case "draft":
      return <EmailComposeCard emailData={item.email} layout="page" />;
    case "approval":
      return <ApprovalRequestSection data={item.approval} />;
    case "reconnect":
      return <ReconnectCard item={item} />;
  }
}
