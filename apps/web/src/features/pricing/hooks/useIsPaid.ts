"use client";

import {
  useIsSubscriptionStatusUnknown,
  useUserSubscriptionStatus,
} from "./usePricing";

export interface IsPaidResult {
  isPaid: boolean;
  /**
   * True while plan status isn't yet known (cold cache, rehydrating user
   * store, or a disabled/pending query) — derived from `data === undefined`,
   * never `isLoading` (a v5 disabled query reports false despite never fetching).
   * INVARIANT: never treat this as "not paid"; gate on `!isUnknown` and
   * assume-paid while unknown — the backend's 402 is the real enforcement.
   */
  isUnknown: boolean;
  /**
   * Whether this account has ever held a subscription — what separates a
   * lapsed customer from a never-paid one for copy (`paywallCopyFor`).
   * Undefined while unknown.
   */
  hasEverSubscribed: boolean | undefined;
  /**
   * Whether their subscription is on hold after a failed payment. It is still
   * theirs: a working card brings it back, and a new one would bill them twice.
   * A `failed` subscription is over and cannot be brought back.
   */
  paymentFailed: boolean;
}

/**
 * Whether the signed-in user has an active Pro subscription. Reuses the same
 * `["subscription-status"]` react-query cache that `usePricing` /
 * `SubscriptionSettings` already populate — never issues a second fetch. A
 * logged-out user is never treated as paid.
 */
export function useIsPaid(): IsPaidResult {
  const { data: subscriptionStatus } = useUserSubscriptionStatus();
  const isUnknown = useIsSubscriptionStatusUnknown();

  const isPaid = !isUnknown && subscriptionStatus?.plan_type === "pro";

  return {
    isPaid,
    isUnknown,
    paymentFailed:
      !isPaid && subscriptionStatus?.latest_subscription?.status === "on_hold",
    hasEverSubscribed: subscriptionStatus?.has_ever_subscribed,
  };
}
