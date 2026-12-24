import type {
  AuthenticatedUserResponse,
  Mascot,
} from "@gaia/shared/api/generated";
import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Storage from "expo-sqlite/kv-store";
import { useEffect, useState } from "react";
import { accountQuery } from "@/features/settings/settings-api";
import { api } from "@/lib/api";
import { useSessionStore } from "@/lib/session";

const keptKey = (userId: string) => `gaia.mascot.${userId}`;

function readKept(userId: string | undefined): Mascot | undefined {
  const kept = userId && Storage.getItemSync(keptKey(userId));
  return kept ? (JSON.parse(kept) as Mascot) : undefined;
}

/** The user's own GAIA, or the plain one until they have theirs. The last one seen is there from the first frame. */
export function useMyMascot(): Mascot {
  const userId = useSessionStore(({ session }) => session?.user.id);
  const [kept] = useState(() => readKept(userId));
  const { data: account } = useQuery({
    ...accountQuery,
    enabled: userId !== undefined,
  });
  const mascot = account?.mascot;
  useEffect(() => {
    if (userId && mascot)
      Storage.setItemSync(keptKey(userId), JSON.stringify(mascot));
  }, [userId, mascot]);
  return mascot ?? kept ?? DEFAULT_MASCOT;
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
