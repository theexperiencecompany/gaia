import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  ConnectedAppAccess,
  ConnectedAppListResponse,
} from "../api/generated";

/** What an app may do with someone's GAIA. */
export const ACCESS_LABELS: Record<ConnectedAppAccess, string> = {
  read: "Read only",
  read_write: "Read and change",
};

/** What someone is asked before an app loses its access. */
export const disconnectQuestion = (name: string) => ({
  title: `Disconnect ${name}?`,
  message: `${name} loses access to your GAIA right away. To use it again, connect it from the app.`,
});

/** The app's calls for the apps someone lets use their GAIA. */
export interface ConnectedAppsApi {
  list: () => Promise<ConnectedAppListResponse>;
  disconnect: (grantId: string) => Promise<unknown>;
  makeReadOnly: (grantId: string) => Promise<unknown>;
}

const connectedAppsKey = ["connected-apps"] as const;

interface ConnectedAppsOptions {
  /** Asks again when they come back to the app: another app is connected from inside it. */
  refetchesOnReturn?: boolean;
}

/** The apps someone lets use their GAIA, and taking that back. */
export function useConnectedApps(
  api: ConnectedAppsApi,
  { refetchesOnReturn = false }: ConnectedAppsOptions = {},
) {
  const queryClient = useQueryClient();
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: connectedAppsKey });

  const query = useQuery({
    queryKey: connectedAppsKey,
    queryFn: async () => (await api.list()).apps,
    refetchOnWindowFocus: refetchesOnReturn,
  });

  // On failure too: the server may have applied the change before the response was lost.
  const disconnect = useMutation({
    mutationFn: api.disconnect,
    onSettled: refresh,
  });
  const makeReadOnly = useMutation({
    mutationFn: api.makeReadOnly,
    onSettled: refresh,
  });

  return {
    apps: query.data,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    refetch: query.refetch,
    disconnect: disconnect.mutate,
    disconnectingId: disconnect.isPending ? disconnect.variables : null,
    makeReadOnly: makeReadOnly.mutate,
    makingReadOnlyId: makeReadOnly.isPending ? makeReadOnly.variables : null,
  };
}
