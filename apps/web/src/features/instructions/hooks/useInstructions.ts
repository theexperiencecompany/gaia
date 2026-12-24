import { useInstructionsDraft } from "@shared/settings/instructions";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "@/lib/toast";

import {
  instructionsApi,
  instructionsConflictRevision,
  instructionsQueryOptions,
} from "../api/instructionsApi";

/** Load, edit and save one scope's instructions ("global" or an integration id). */
export const useInstructions = (scope: string) => {
  const queryClient = useQueryClient();
  const query = useQuery(instructionsQueryOptions(scope));
  const mutation = useMutation({
    mutationFn: (body: Parameters<typeof instructionsApi.update>[1]) =>
      instructionsApi.update(scope, body),
    onSuccess: (saved) =>
      queryClient.setQueryData(instructionsQueryOptions(scope).queryKey, saved),
  });
  const draft = useInstructionsDraft({
    saved: query.data,
    update: mutation.mutateAsync,
    reload: () => queryClient.fetchQuery(instructionsQueryOptions(scope)),
    conflictRevisionOf: instructionsConflictRevision,
    onSaved: () => toast.success("Instructions saved"),
    onError: (error, fallback) =>
      toast.error(error instanceof Error ? error.message : fallback),
  });

  return {
    ...draft,
    instructions: query.data,
    isLoading: query.isLoading,
    loadFailed: query.isError,
    isRefreshing: query.isFetching,
    isSaving: mutation.isPending,
  };
};

export type UseInstructionsResult = ReturnType<typeof useInstructions>;
