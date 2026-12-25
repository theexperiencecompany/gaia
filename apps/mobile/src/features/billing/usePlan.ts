import type { UserSubscriptionStatus } from "@gaia/shared/api/generated";
import { APPLE_SUBSCRIPTIONS_URL } from "@gaia/shared/constants/billing";
import { type PlanAction, planScreen } from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { Alert, AppState, Linking } from "react-native";
import { toast } from "sonner-native";
import { subscriptionStatusQuery } from "@/features/settings/settings-api";
import { api } from "@/lib/api";

/** The signed-in person's plan in the app's words; undefined until known, which is never "not paid". */
export function usePlan() {
  const { data, isError, error, isLoading, refetch } = useQuery(
    subscriptionStatusQuery,
  );
  const plan = data && planScreen(data);
  return {
    plan,
    status: data,
    /** They have no Pro, or it will end unless they act. */
    needsAttention: Boolean(
      plan?.problem || (data && data.plan_type !== "pro"),
    ),
    isError,
    error,
    isLoading,
    refetch,
  };
}

/** Does what a plan's button says: opens Apple's own page, or cancels a web plan's renewal. */
export function usePlanActions() {
  const queryClient = useQueryClient();
  const cancelWeb = useMutation({
    mutationFn: () =>
      api.post<UserSubscriptionStatus>("/payments/subscriptions/cancel"),
    onSuccess: (status) =>
      queryClient.setQueryData(subscriptionStatusQuery.queryKey, status),
    onError: () => toast.error("Couldn't cancel. Try again."),
  });

  // A change made with Apple reaches the server while this app is behind Apple's page.
  useEffect(() => {
    const listener = AppState.addEventListener("change", (state) => {
      if (state === "active")
        void queryClient.invalidateQueries({
          queryKey: subscriptionStatusQuery.queryKey,
        });
    });
    return () => listener.remove();
  }, [queryClient]);

  const run = (action: PlanAction) => {
    if (action.kind === "apple") {
      void Linking.openURL(APPLE_SUBSCRIPTIONS_URL);
      return;
    }
    const { keepsProUntil } = action;
    Alert.alert(
      "Cancel GAIA Pro?",
      keepsProUntil
        ? `You keep it until ${keepsProUntil}.`
        : "It ends after the period you already paid for.",
      [
        { text: "Keep it", style: "cancel" },
        {
          text: "Cancel renewal",
          style: "destructive",
          onPress: () => cancelWeb.mutate(),
        },
      ],
    );
  };

  return { run, isCancelling: cancelWeb.isPending };
}
