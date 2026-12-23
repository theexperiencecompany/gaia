"use client";

import type { ChannelPlatform } from "@gaia/shared/types";
import { channelToggleMutation } from "@shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  channelPreferencesQuery,
  preferencesApi,
} from "@/features/settings/api/preferencesApi";
import { toast } from "@/lib/toast";

/**
 * The user's stored channel switches. Null until loaded: a stand-in would show a
 * channel the user switched off as on, and toggling from it writes the wrong value.
 */
export function useChannelPreferences() {
  const qc = useQueryClient();
  const { data, isError, refetch } = useQuery(channelPreferencesQuery());
  const mutation = useMutation(
    channelToggleMutation({
      api: preferencesApi,
      cache: qc,
      onError: (message) => toast.error(message),
    }),
  );

  return {
    preferences: data ?? null,
    loadFailed: isError,
    refetch: () => void refetch(),
    toggle: (channel: ChannelPlatform, enabled: boolean) =>
      mutation.mutate({ channel, enabled }),
  };
}
