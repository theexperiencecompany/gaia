import type { Mascot } from "@shared/api/generated";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  patchCurrentUser,
  useCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";
import { mascotApi } from "@/features/mascot/api/mascotApi";
import { DEFAULT_MASCOT } from "@/features/mascot/config/mascot";

/** The user's own GAIA, or the plain one until they have met theirs. */
export const useMascot = (): Mascot =>
  useCurrentUser()?.mascot ?? DEFAULT_MASCOT;

/** Save the user's GAIA: every one on the page changes at once, and changes back if the save fails. */
export function useSaveMascot() {
  const queryClient = useQueryClient();
  const before = useCurrentUser()?.mascot;
  return useMutation({
    mutationFn: mascotApi.save,
    onMutate: (mascot: Mascot) => {
      patchCurrentUser(queryClient, { mascot });
      return { before };
    },
    onSuccess: (mascot) => patchCurrentUser(queryClient, { mascot }),
    onError: (_error, _mascot, context) =>
      patchCurrentUser(queryClient, { mascot: context?.before }),
  });
}
