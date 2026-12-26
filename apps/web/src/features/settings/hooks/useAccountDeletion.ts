"use client";

import { ApiError } from "@shared/api";
import {
  ACCOUNT_DELETION_COPY,
  accountDeletionOptions,
} from "@shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CURRENT_USER_QUERY_KEY,
  patchCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";
import { accountDeletionApi } from "@/features/settings/api/accountDeletionApi";
import { toast } from "@/lib/toast";

const messageOf = (error: unknown, fallback: string): string =>
  error instanceof ApiError && error.envelope ? error.message : fallback;

/** Whether this account can be deleted, and deleting it: the app locks as soon as the API says so. */
export function useDeleteAccount() {
  const queryClient = useQueryClient();
  const { data: status } = useQuery(accountDeletionOptions(accountDeletionApi));
  const request = useMutation({
    mutationFn: accountDeletionApi.request,
    onSuccess: (deletion) => patchCurrentUser(queryClient, { deletion }),
  });
  return {
    status,
    deleteAccount: request.mutate,
    isDeleting: request.isPending,
    error: request.error
      ? messageOf(request.error, ACCOUNT_DELETION_COPY.requestFailed)
      : null,
    clearError: request.reset,
  };
}

/** Taking a deletion back. Everything but the user is read again: the deletion ended apps and a plan. */
export function useRestoreAccount() {
  const queryClient = useQueryClient();
  const { data: status } = useQuery(accountDeletionOptions(accountDeletionApi));
  const restore = useMutation({
    mutationFn: accountDeletionApi.restore,
    onSuccess: () => {
      queryClient.removeQueries({
        predicate: ({ queryKey }) => queryKey[0] !== CURRENT_USER_QUERY_KEY[0],
      });
      patchCurrentUser(queryClient, { deletion: null });
      toast.success(ACCOUNT_DELETION_COPY.restored);
    },
  });
  return {
    status,
    restoreAccount: () => restore.mutate(),
    isRestoring: restore.isPending,
    error: restore.error
      ? messageOf(restore.error, ACCOUNT_DELETION_COPY.restoreFailed)
      : null,
  };
}
