/**
 * useTriggerSchemas Hook
 *
 * Fetches trigger schemas from backend API.
 * Backend is the single source of truth for schema definitions.
 */

import { type UseQueryOptions, useQuery } from "@tanstack/react-query";

import { triggersApi } from "@/features/tasks/triggers/api";

import type { TriggerSchema } from "@/features/tasks/triggers/types";

export const useTriggerSchemas = (
  options?: Partial<UseQueryOptions<TriggerSchema[], Error>>,
) => {
  return useQuery({
    queryKey: ["triggerSchemas"],
    queryFn: async () => {
      const response = await triggersApi.schemas();
      return response;
    },
    staleTime: 5 * 60 * 1000, // 5 minutes
    gcTime: 10 * 60 * 1000, // 10 minutes
    refetchOnWindowFocus: false,
    ...options,
  });
};
