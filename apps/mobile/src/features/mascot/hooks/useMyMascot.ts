import type {
  AuthenticatedUserResponse,
  Mascot,
} from "@gaia/shared/api/generated";
import { useQueryClient } from "@tanstack/react-query";
import { accountQuery } from "@/features/settings/settings-api";
import { api } from "@/lib/api";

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
