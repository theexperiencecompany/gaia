"use client";

import {
  chatChannelOrderMutation,
  type ReachPlace,
  usableInPriorityOrder,
  usablePlaces,
  withPlaceFirst,
} from "@shared/settings/reachPlaces";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { NotificationPlatform } from "@/features/notification/constants";
import {
  chatChannelPriorityQuery,
  preferencesApi,
} from "@/features/settings/api/preferencesApi";
import { toast } from "@/lib/toast";

interface UseChatChannelSettings {
  /** The places the user can be reached on, in priority order: GAIA uses the first. Null until the stored order loads. */
  placeOrder: ReachPlace[] | null;
  /** The stored order could not be read. */
  loadFailed: boolean;
  refetch: () => void;
  /** True while a save is in flight, so two choices can't race each other. */
  saving: boolean;
  putFirst: (place: ReachPlace) => void;
}

/**
 * Owns where GAIA reaches the user first: the stored priority order,
 * persisted immediately and rolled back on failure.
 */
export function useChatChannelSettings(
  linkedPlatforms: NotificationPlatform[],
): UseChatChannelSettings {
  const qc = useQueryClient();
  const { data, isError, refetch } = useQuery(chatChannelPriorityQuery());

  const mutation = useMutation(
    chatChannelOrderMutation({
      api: preferencesApi,
      cache: qc,
      onError: (message) => toast.error(message),
    }),
  );

  const usable = data ? usablePlaces(data, linkedPlatforms) : [];
  const placeOrder = data ? usableInPriorityOrder(data.priority, usable) : null;

  return {
    placeOrder,
    loadFailed: isError,
    refetch: () => void refetch(),
    saving: mutation.isPending,
    putFirst: (place) => {
      if (!data || placeOrder?.[0] === place) return;
      mutation.mutate({
        ...data,
        priority: withPlaceFirst(data.priority, usable, place),
      });
    },
  };
}
