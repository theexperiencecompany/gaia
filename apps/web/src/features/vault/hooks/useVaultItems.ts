import type {
  CreateVaultItemRequest,
  UpdateVaultItemRequest,
  VaultItemResponse,
  VaultKindSpec,
} from "@shared/api/generated";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { vaultApi } from "../api/vaultApi";

const vaultItemsKey = ["vault-items"] as const;

/** The user's vault as settings shows it, and every change it can make; no value ever comes back. */
export function useVaultItems() {
  const queryClient = useQueryClient();
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: vaultItemsKey });

  const query = useQuery({
    queryKey: vaultItemsKey,
    queryFn: () => vaultApi.listItems(),
  });

  const create = useMutation({
    mutationFn: (body: CreateVaultItemRequest) => vaultApi.createItem(body),
    onSuccess: refresh,
  });
  const update = useMutation({
    mutationFn: ({
      itemId,
      body,
    }: {
      itemId: string;
      body: UpdateVaultItemRequest;
    }) => vaultApi.updateItem(itemId, body),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (itemId: string) => vaultApi.deleteItem(itemId),
    onSuccess: refresh,
  });
  const revoke = useMutation({
    mutationFn: (grantId: number) => vaultApi.revokeGrant(grantId),
    onSuccess: refresh,
  });

  return {
    items: query.data?.items ?? ([] as VaultItemResponse[]),
    /** Every kind and its form, as the API checks them. */
    kinds: query.data?.kinds ?? ([] as VaultKindSpec[]),
    isLoading: query.isLoading,
    error: query.error,
    refetch: query.refetch,
    createItem: create.mutateAsync,
    updateItem: update.mutateAsync,
    isSaving: create.isPending || update.isPending,
    deleteItem: remove.mutate,
    deletingId: remove.isPending ? remove.variables : null,
    revokeGrant: revoke.mutate,
    revokingId: revoke.isPending ? revoke.variables : null,
  };
}
