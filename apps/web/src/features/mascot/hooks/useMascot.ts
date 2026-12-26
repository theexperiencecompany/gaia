import type { Mascot } from "@shared/api/generated";
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  CURRENT_USER_QUERY_KEY,
  patchCurrentUser,
  useCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";
import { mascotApi } from "@/features/mascot/api/mascotApi";

/** The user's own GAIA, or the plain one until they have made theirs. */
export const useMascot = (): Mascot =>
  useCurrentUser()?.mascot ?? DEFAULT_MASCOT;

/** Ask the server again for the user's GAIA: it may have been dressed on the phone since this page was opened. */
export function useRefreshedMascot(): Mascot {
  const queryClient = useQueryClient();
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: CURRENT_USER_QUERY_KEY });
  }, [queryClient]);
  return useMascot();
}

/** Save the user's GAIA; the rest of the app has it once the server does. */
export function useSaveMascot() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: mascotApi.save,
    onSuccess: (mascot) => patchCurrentUser(queryClient, { mascot }),
  });
}
