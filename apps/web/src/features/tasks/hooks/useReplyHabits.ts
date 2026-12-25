"use client";

import type { ReplyKind } from "@shared/api/generated";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { inboxApi } from "@/features/tasks/api/inboxApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";

/** Which kinds of reply GAIA sends by itself, and the ones it could after a few yeses. */
export function useReplyHabits() {
  const queryClient = useQueryClient();
  const isSignedIn = Boolean(useCurrentUser()?.user_id);
  const { data } = useQuery({
    queryKey: taskKeys.replyHabits,
    queryFn: inboxApi.habits,
    enabled: isSignedIn,
  });
  const decide = async (kind: ReplyKind, isAuto: boolean) => {
    try {
      queryClient.setQueryData(
        taskKeys.replyHabits,
        await inboxApi.setHabit(kind, isAuto),
      );
    } catch {
      // The API client has said why; the switch goes back to what is true.
      await queryClient.invalidateQueries({ queryKey: taskKeys.replyHabits });
    }
  };
  return { habits: data?.habits ?? [], decide };
}
