import type {
  AuthenticatedUserResponse,
  Mascot,
} from "@gaia/shared/api/generated";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { accountQuery } from "@/features/settings/settings-api";
import { api } from "@/lib/api";
import { useSessionStore } from "@/lib/session";
import { lastSeenMascot, rememberMascot } from "../last-seen";

/** The user's own GAIA, or the plain one until they have theirs. The last one seen is there from the first frame. */
export function useMyMascot(): Mascot {
  const userId = useSessionStore(({ session }) => session?.user.id);
  const [kept] = useState(lastSeenMascot);
  const { data: account } = useQuery({
    ...accountQuery,
    enabled: userId !== undefined,
  });
  const mascot = account?.mascot;
  useEffect(() => {
    if (mascot) rememberMascot(mascot);
  }, [mascot]);
  return mascot ?? kept;
}

/** Keep the user's GAIA. Every one in the app wears it at once, and changes back if it was not kept. */
export function useSaveMascot() {
  const cache = useQueryClient();
  const show = (mascot: AuthenticatedUserResponse["mascot"]) =>
    cache.setQueryData<AuthenticatedUserResponse>(
      accountQuery.queryKey,
      (account) => account && { ...account, mascot },
    );
  return async (mascot: Mascot): Promise<Mascot> => {
    const before = cache.getQueryData<AuthenticatedUserResponse>(
      accountQuery.queryKey,
    )?.mascot;
    show(mascot);
    try {
      return await api.put<Mascot>("/user/mascot", mascot);
    } catch (error) {
      show(before);
      throw error;
    }
  };
}
