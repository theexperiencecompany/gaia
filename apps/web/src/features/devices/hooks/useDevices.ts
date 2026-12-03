import type { CapabilityCatalogResponse } from "@shared/api/generated";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { devicesApi } from "../api/devicesApi";
import type { Device } from "../types";

const devicesKey = ["devices"] as const;
const capabilitiesKey = ["device-capabilities"] as const;

interface GrantVars {
  deviceId: string;
  capability: string;
}

export function useDevices() {
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: devicesKey,
    queryFn: async () => (await devicesApi.list()).devices,
    // Presence flips when a daemon connects/disconnects; keep it reasonably fresh.
    refetchInterval: 15_000,
  });

  // Static for the life of the build; the catalog only changes with a deploy.
  const catalogQuery = useQuery({
    queryKey: capabilitiesKey,
    queryFn: async () =>
      (await devicesApi.capabilities()) as CapabilityCatalogResponse,
    staleTime: Number.POSITIVE_INFINITY,
  });

  const revoke = useMutation({
    mutationFn: (deviceId: string) => devicesApi.revoke(deviceId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: devicesKey });
    },
  });

  const grant = useMutation({
    mutationFn: (vars: GrantVars) =>
      devicesApi.grantCapability(vars.deviceId, vars.capability),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: devicesKey });
    },
  });

  const revokeCapability = useMutation({
    mutationFn: (vars: GrantVars) =>
      devicesApi.revokeCapability(vars.deviceId, vars.capability),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: devicesKey });
    },
  });

  // Only one capability can be changing at a time from this panel.
  const togglingCapability = grant.isPending
    ? (grant.variables?.capability ?? null)
    : revokeCapability.isPending
      ? (revokeCapability.variables?.capability ?? null)
      : null;

  return {
    devices: (query.data ?? []) as Device[],
    isLoading: query.isLoading,
    error: query.error as Error | null,
    refetch: query.refetch,
    catalog: (catalogQuery.data ?? null) as CapabilityCatalogResponse | null,
    // mutate (not mutateAsync) so a failed revoke is handled by React Query and
    // doesn't surface as an unhandled promise rejection at the call site.
    revokeDevice: revoke.mutate,
    // The specific device being revoked, so only its row shows a loading state.
    revokingId: revoke.isPending ? revoke.variables : null,
    grantCapability: (deviceId: string, capability: string) =>
      grant.mutate({ deviceId, capability }),
    revokeCapability: (deviceId: string, capability: string) =>
      revokeCapability.mutate({ deviceId, capability }),
    togglingCapability,
  };
}
