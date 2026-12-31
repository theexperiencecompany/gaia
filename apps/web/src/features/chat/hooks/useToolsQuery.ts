import { useQuery } from "@tanstack/react-query";

import { integrationQueries } from "@/features/integrations/api/queries";
import { useIdleReady } from "@/hooks/useIdleReady";

import type { ToolInfo } from "../api/toolsApi";

export interface UseToolsQueryReturn {
  tools: ToolInfo[];
  isLoading: boolean;
  error: string | null;
  refetch: () => void;
}

/**
 * React Query hook for fetching available tools with caching.
 * Defers the initial network fetch until browser idle so cold /c hydration
 * doesn't compete with the tool catalog, unless immediately enabled (e.g. `/` opened).
 */
export const useToolsQuery = (immediate = false): UseToolsQueryReturn => {
  const idleReady = useIdleReady(immediate);

  const { data, isLoading, error, refetch } = useQuery({
    ...integrationQueries.availableTools(),
    enabled: immediate || idleReady,
    staleTime: 5 * 60 * 1000, // 5 minutes - reduced to allow faster updates after MCP connection
    gcTime: 30 * 60 * 1000, // 30 minutes - keep in cache
    retry: 2,
    refetchOnWindowFocus: false, // Don't refetch when user focuses window
  });

  return {
    tools: data?.tools || [],
    isLoading,
    error:
      error &&
      (error instanceof Error ? error.message : "Failed to load tools"),
    refetch,
  };
};
