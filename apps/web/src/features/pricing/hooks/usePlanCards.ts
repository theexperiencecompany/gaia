"use client";

import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";

import type { Plan } from "../api/pricingApi";
import { MONTHS_PER_YEAR } from "../constants";
import { getPlanViewerState, type PlanViewerState } from "../types";
import { isMonthlyTwin } from "../utils/annualSavings";
import { isEnterprisePlan, isProPlan } from "../utils/planPredicates";
import { useIsSubscriptionStatusUnknown, usePricing } from "./usePricing";

export interface PlanCard {
  plan: Plan;
  isPro: boolean;
  /** Twelve monthly payments, for a yearly plan to be compared against. */
  originalPrice: number | undefined;
  planViewerState: PlanViewerState;
}

interface PlanCards {
  /** "unsold" on an instance that sells nothing, so has no plans to show. */
  state: "unsold" | "loading" | "error" | "empty" | "ready";
  /** The priced tiers of the chosen billing period, cheapest first. */
  cards: PlanCard[];
  enterprisePlan: Plan | undefined;
}

/** The plans on sale, and where the viewer stands with each: read by every surface that shows a price. */
export function usePlanCards(
  durationIsMonth: boolean,
  initialPlans: Plan[],
): PlanCards {
  const { plans, isLoading, error, subscriptionStatus } =
    usePricing(initialPlans);
  const isSignedIn = !!useCurrentUser()?.user_id;
  // While the plan status is genuinely not known yet, never infer "not subscribed":
  // that would sell a payer a second subscription.
  const isStatusUnknown = useIsSubscriptionStatusUnknown();
  const billingEnabled = useDeployment().bills;

  if (!billingEnabled)
    return { state: "unsold", cards: [], enterprisePlan: undefined };
  if (!plans || plans.length === 0) {
    // With no plans yet, a load in flight wins over an error, and an error over "none".
    const failed = error ? "error" : "empty";
    return {
      state: isLoading ? "loading" : failed,
      cards: [],
      enterprisePlan: undefined,
    };
  }

  const duration = durationIsMonth ? "monthly" : "yearly";
  const cards = plans
    // GAIA is paid-only, so a $0 row that slips through from the backend is not a tier.
    .filter(
      (plan) =>
        !isEnterprisePlan(plan) &&
        plan.amount > 0 &&
        plan.duration === duration,
    )
    .toSorted((a, b) => a.amount - b.amount)
    .map((plan): PlanCard => {
      const isPro = isProPlan(plan);
      const monthlyTwin = durationIsMonth
        ? undefined
        : plans.find((candidate) => isMonthlyTwin(candidate, plan));
      // current_plan can be null on an active subscription whose product left the list, so
      // plan_type decides for Pro, the only paid tier.
      const isSubscribed = isPro
        ? subscriptionStatus?.plan_type === "pro"
        : subscriptionStatus?.current_plan?.name === plan.name;
      return {
        plan,
        isPro,
        originalPrice: monthlyTwin && monthlyTwin.amount * MONTHS_PER_YEAR,
        planViewerState: getPlanViewerState({
          isSubscriptionStatusUnknown: isSignedIn && isStatusUnknown,
          isCurrentPlan: isSignedIn && !!subscriptionStatus && isSubscribed,
          hasActiveSubscription:
            isSignedIn &&
            !!subscriptionStatus?.is_subscribed &&
            subscriptionStatus.subscription?.status === "active",
        }),
      };
    });
  return {
    state: "ready",
    cards,
    enterprisePlan: plans.find(isEnterprisePlan),
  };
}
