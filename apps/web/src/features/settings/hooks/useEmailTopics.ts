"use client";

import type { EmailTopicPreferences } from "@shared/api/generated";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  emailTopicsQuery,
  preferencesApi,
} from "@/features/settings/api/preferencesApi";
import { toast } from "@/lib/toast";

/** A sort of email with its own switch; briefs keep theirs with the rest of their settings. */
export type EmailTopicSwitch = keyof EmailTopicPreferences;

interface TopicToggle {
  topic: EmailTopicSwitch;
  enabled: boolean;
}

/** Which sorts of email the user left on, null until loaded. A switch flips at once and goes back if the save fails. */
export function useEmailTopics() {
  const qc = useQueryClient();
  const { queryKey } = emailTopicsQuery();
  const { data, isError, refetch } = useQuery(emailTopicsQuery());
  const mutation = useMutation({
    mutationFn: ({ topic, enabled }: TopicToggle) =>
      preferencesApi.updateEmailTopic(topic, enabled),
    onMutate: async ({ topic, enabled }) => {
      await qc.cancelQueries({ queryKey });
      const previous = qc.getQueryData(queryKey);
      if (previous)
        qc.setQueryData(queryKey, { ...previous, [topic]: enabled });
      return { previous };
    },
    onError: (_error, _toggle, context) => {
      qc.setQueryData(queryKey, context?.previous);
      toast.error("Couldn't save that. Your emails are unchanged.");
    },
    onSuccess: (stored) => qc.setQueryData(queryKey, stored),
  });

  return {
    topics: data ?? null,
    loadFailed: isError,
    refetch: () => void refetch(),
    toggle: (topic: EmailTopicSwitch, enabled: boolean) =>
      mutation.mutate({ topic, enabled }),
  };
}
