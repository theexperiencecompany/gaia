import type { Mascot } from "@shared/api/generated";
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  patchCurrentUser,
  useCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";
import { mascotApi } from "@/features/mascot/api/mascotApi";

/** The user's own GAIA, or the plain one until they have made theirs. */
export const useMascot = (): Mascot =>
  useCurrentUser()?.mascot ?? DEFAULT_MASCOT;

/** Save the user's GAIA; the rest of the app has it once the server does. */
export function useSaveMascot() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: mascotApi.save,
    onSuccess: (mascot) => patchCurrentUser(queryClient, { mascot }),
  });
}
