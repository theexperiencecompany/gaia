import type { ToolsListResponse } from "@gaia/shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

const STALE_AFTER_MS = 5 * 60 * 1000;

/** Every tool GAIA can be told to use, with the ones whose app is not connected marked locked. */
export function useTools(isEnabled: boolean) {
  return useQuery({
    queryKey: ["tools"],
    queryFn: () => api.get<ToolsListResponse>("/tools"),
    staleTime: STALE_AFTER_MS,
    enabled: isEnabled,
  });
}
