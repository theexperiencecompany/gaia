import type { OnboardingPreferences } from "@gaia/shared/api/generated";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner-native";
import { accountQuery, profileApi } from "../settings-api";

/** The user's saved preferences, changed on screen at once and put back if the save fails. */
export function usePreferences() {
  const cache = useQueryClient();
  const { data: account, isError, refetch } = useQuery(accountQuery);
  const { mutate } = useMutation({
    mutationFn: profileApi.updatePreferences,
    onError: () => toast.error("Couldn't save that"),
    onSettled: () =>
      cache.invalidateQueries({ queryKey: accountQuery.queryKey }),
  });
  const preferences = account?.onboarding.preferences;
  const update = (change: OnboardingPreferences) => {
    if (!account) return;
    cache.setQueryData(accountQuery.queryKey, {
      ...account,
      onboarding: {
        ...account.onboarding,
        preferences: { ...preferences, ...change },
      },
    });
    mutate({
      profession: preferences?.profession,
      response_style: preferences?.response_style,
      ...change,
    });
  };
  return { isKnown: Boolean(account), preferences, isError, refetch, update };
}
