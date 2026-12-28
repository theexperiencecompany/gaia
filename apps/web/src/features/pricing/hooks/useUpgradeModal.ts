"use client";

import { useEffect } from "react";
import { ACCOUNT_PATH } from "@/features/auth/constants";
import { useLogout } from "@/features/auth/hooks/useLogout";
import { usePathname, useRouter } from "@/i18n/navigation";
import { track } from "@/lib/analytics";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

import { PLAN_PAGE_PATH, paywallCopyFor } from "../constants";
import { isProPlan } from "../utils/planPredicates";
import { useClearPaywallWhenPaid } from "./useClearPaywallWhenPaid";
import { useDodoPayments } from "./useDodoPayments";
import { useIsPaid } from "./useIsPaid";
import { usePricing } from "./usePricing";

export function useUpgradeModal() {
  const { open, offer, dismissible, closeModal } = useUpgradeModalStore();
  const pathname = usePathname();
  const { plans } = usePricing();
  const { logout } = useLogout();
  const { openCheckoutOverlay, checkoutPhase } = useDodoPayments();
  const router = useRouter();
  const { hasEverSubscribed, paymentFailed } = useIsPaid();
  const copy = paywallCopyFor({ hasEverSubscribed, paymentFailed });
  const isConfirming =
    checkoutPhase === "confirming" || checkoutPhase === "timeout";
  // The wizard owns payment on its own stage; a 402 from a background request
  // there must not stack this modal on top of it.
  const isOnboardingRoute = pathname === "/onboarding";
  // The one page where a failed payment is fixed must not be covered by the wall about it,
  // nor the one where an account is deleted.
  const isHidden =
    isOnboardingRoute ||
    pathname === ACCOUNT_PATH ||
    (paymentFailed && pathname === PLAN_PAGE_PATH);

  useClearPaywallWhenPaid();

  // The impression: one per wall that actually reached the screen — whether it
  // rendered is the one thing only the browser knows. Must not fire where the
  // wall is hidden or re-fire on another 402 while a wall is open.
  useEffect(() => {
    if (!open || isHidden) return;
    const {
      dismissible: shownAsDismissible,
      offer: shownOffer,
      source,
    } = useUpgradeModalStore.getState();
    track("paywall:modal_viewed", {
      dismissible: shownAsDismissible,
      has_discount_code: Boolean(shownOffer?.discountCode),
      source: source ?? undefined,
    });
  }, [open, isHidden]);

  // Monthly Pro is the default enforcement offer — same tier PricingCards
  // leads with, just without the billing-period tabs (that mode has one job).
  const proPlan = plans.find(
    (plan) => isProPlan(plan) && plan.duration === "monthly",
  );

  const handleSubscribe = () => {
    if (paymentFailed) {
      // The wall itself refuses this, and is back on every other page.
      closeModal();
      router.push(PLAN_PAGE_PATH);
      return;
    }
    void openCheckoutOverlay("monthly", { source: "paywall_modal" });
  };

  return {
    open,
    offerMessage: offer?.message,
    discountCode: offer?.discountCode,
    discountPercent: offer?.discountPercent,
    dismissible,
    closeModal,
    plans,
    proPlan,
    copy,
    isConfirming,
    checkoutPhase,
    handleSubscribe,
    logout,
    paymentFailed,
    isHidden,
  };
}
