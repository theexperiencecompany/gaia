"use client";

import {
  type DashboardConversation,
  DashboardPage,
} from "@heygaia/effect-ui/pages/dashboard/DashboardPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectDashboardPage({
  apiBaseUrl,
  conversations,
  conversationsLoading,
}: {
  apiBaseUrl: string;
  conversations: readonly DashboardConversation[];
  conversationsLoading: boolean;
}) {
  const props = useMemo(
    () => ({ conversations, conversationsLoading }),
    [conversations, conversationsLoading],
  );

  return (
    <EffectRoot
      component={DashboardPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
