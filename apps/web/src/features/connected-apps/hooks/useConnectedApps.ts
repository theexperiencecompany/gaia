import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { connectedAppsApi } from "../api/connectedAppsApi";

const connectedAppsKey = ["connected-apps"] as const;

export function useConnectedApps() {
  const queryClient = useQueryClient();
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: connectedAppsKey });

  const query = useQuery({
    queryKey: connectedAppsKey,
    queryFn: async () => (await connectedAppsApi.list()).apps,
  });

  // On failure too: the server may have applied the change before the response was lost.
  const disconnect = useMutation({
    mutationFn: connectedAppsApi.disconnect,
    onSettled: refresh,
  });

  const makeReadOnly = useMutation({
    mutationFn: connectedAppsApi.makeReadOnly,
    onSettled: refresh,
  });

  return {
    apps: query.data ?? [],
    isLoading: query.isLoading,
    isError: query.isError,
    refetch: query.refetch,
    disconnect: disconnect.mutate,
    disconnectingId: disconnect.isPending ? disconnect.variables : null,
    makeReadOnly: makeReadOnly.mutate,
    makingReadOnlyId: makeReadOnly.isPending ? makeReadOnly.variables : null,
  };
}
