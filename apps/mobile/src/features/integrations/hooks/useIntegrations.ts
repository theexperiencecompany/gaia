import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";
import {
  type ConnectIntegrationResult,
  connectIntegration,
  disconnectIntegration,
  fetchIntegrations,
} from "../api/integrations-api";
import type { Integration } from "../types";

const INTEGRATIONS_QUERY_KEY = ["integrations"] as const;

export interface UseIntegrationsResult {
  integrations: Integration[];
  isLoading: boolean;
  error: Error | null;
  refetch: () => void;
  connect: (integrationId: string) => Promise<ConnectIntegrationResult>;
  disconnect: (integrationId: string) => Promise<boolean>;
}

export function useIntegrations(): UseIntegrationsResult {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: INTEGRATIONS_QUERY_KEY,
    queryFn: fetchIntegrations,
    staleTime: 30_000,
  });
  const integrations = useMemo(() => query.data ?? [], [query.data]);
  const refetch = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: INTEGRATIONS_QUERY_KEY });
  }, [queryClient]);
  const connect = useCallback(
    async (integrationId: string) => {
      const result = await connectIntegration(integrationId);
      refetch();
      return result;
    },
    [refetch],
  );
  const disconnect = useCallback(
    async (integrationId: string) => {
      const ok = await disconnectIntegration(integrationId);
      if (ok) refetch();
      return ok;
    },
    [refetch],
  );
  return {
    integrations,
    isLoading: query.isLoading,
    error: query.error ?? null,
    refetch,
    connect,
    disconnect,
  };
}
