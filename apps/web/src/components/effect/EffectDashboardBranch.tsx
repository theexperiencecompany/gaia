"use client";

import type { DashboardConversation } from "@heygaia/effect-ui/pages/dashboard/DashboardPage";
import dynamic from "next/dynamic";
import { useMemo } from "react";
import { useConversationList } from "@/features/chat/hooks/useConversationList";
import { useSyncStatus } from "@/hooks/useBackgroundSync";

/** Loads the Effect UI chunk only when the ?effect=1 branch renders. */
const EffectDashboardPage = dynamic(
  () =>
    import("./pages/EffectDashboardPage").then(
      (module) => module.EffectDashboardPage,
    ),
  { ssr: false, loading: () => null },
);

/**
 * The dashboard's recent conversations are read from the local chat database,
 * not an endpoint, so the same rows `RecentConversationsView` renders are
 * handed to the Effect page as props. Everything else is fetched by the page.
 */
export function EffectDashboardBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  const { conversations } = useConversationList();
  const { initialSyncCompleted } = useSyncStatus();

  const rows = useMemo<readonly DashboardConversation[]>(
    () =>
      conversations.map((conversation) => ({
        conversation_id: conversation.conversation_id,
        title: conversation.title,
        description: conversation.description,
        starred: conversation.starred === true,
        is_system_generated: conversation.is_system_generated === true,
        updated_at: conversation.updated_at,
        messageCount: conversation.messageCount,
      })),
    [conversations],
  );

  // Only show loading when no cache AND initial sync hasn't completed.
  const conversationsLoading = rows.length === 0 && !initialSyncCompleted;

  return (
    <EffectDashboardPage
      apiBaseUrl={apiBaseUrl}
      conversations={rows}
      conversationsLoading={conversationsLoading}
    />
  );
}
