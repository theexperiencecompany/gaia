import type {
  IntegrationAccountsResponse,
  UpdateIntegrationAccountRequest,
} from "@gaia/shared/api/generated";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { accountsApi } from "../api/integrations-api";
import { INTEGRATIONS_QUERY } from "./useIntegrations";

/** The accounts connected to one integration. Any change can end it, so the list is read again too. */
export function useIntegrationAccounts(integrationId: string) {
  const cache = useQueryClient();
  const queryKey = ["integrations", integrationId, "accounts"];
  const query = useQuery({
    queryKey,
    queryFn: () => accountsApi.fetch(integrationId),
    staleTime: 0,
  });
  const onSuccess = (accounts: IntegrationAccountsResponse) => {
    cache.setQueryData(queryKey, accounts);
    void cache.invalidateQueries({
      queryKey: INTEGRATIONS_QUERY.queryKey,
      exact: true,
    });
    void cache.invalidateQueries({ queryKey: ["tools"] });
  };
  const update = useMutation({
    mutationFn: (change: UpdateIntegrationAccountRequest & { id: string }) => {
      const { id, ...body } = change;
      return accountsApi.update(integrationId, id, body);
    },
    onSuccess,
  });
  const remove = useMutation({
    mutationFn: (id: string) => accountsApi.remove(integrationId, id),
    onSuccess,
  });
  return {
    accounts: query.data?.accounts ?? [],
    maxAccounts: query.data?.maxAccounts ?? 0,
    isPending: query.isPending,
    isError: query.isError,
    refetch: query.refetch,
    changingId: update.isPending
      ? update.variables.id
      : remove.isPending
        ? remove.variables
        : null,
    changeFailed: update.isError || remove.isError,
    update: update.mutate,
    remove: remove.mutate,
  };
}
