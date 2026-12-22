"use client";

import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { ADVERTISED_PRO_MONTHLY } from "@/features/pricing/advertisedPrice";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { usePricingCardCta } from "@/features/pricing/hooks/usePricingCardCta";
import { useProMonthlyPlan } from "@/features/pricing/hooks/useProMonthlyPlan";
import { getPlanViewerState } from "@/features/pricing/types";
import { formatWholeOrCents } from "@/features/pricing/utils/money";
import { getDailyPrice } from "@/features/pricing/utils/priceDisplay";

interface DemoCheckout {
  /** "$1": the Pro monthly price per day, from the advertised price every marketing page quotes. */
  dailyPrice: string;
  isDisabled: boolean;
  /** Opens Pro monthly checkout; a logged-out visitor signs in first and lands straight in it. */
  start: () => Promise<void>;
}

/** The demo's one call to action, run through the pricing card's own checkout path. */
export function useDemoCheckout(): DemoCheckout {
  const user = useCurrentUser();
  const { plan } = useProMonthlyPlan();
  const { isPaid, isUnknown } = useIsPaid();
  const cta = usePricingCardCta({
    checkoutSource: "demo",
    price: plan?.amount ?? ADVERTISED_PRO_MONTHLY.amount,
    durationIsMonth: true,
    planId: plan?.dodo_product_id,
    // Pro is the only paid tier, so a paid viewer is on this plan.
    planViewerState: getPlanViewerState({
      isSubscriptionStatusUnknown: !!user?.user_id && isUnknown,
      isCurrentPlan: isPaid,
      hasActiveSubscription: isPaid,
    }),
  });
  return {
    dailyPrice: formatWholeOrCents(
      getDailyPrice(ADVERTISED_PRO_MONTHLY.amount),
      ADVERTISED_PRO_MONTHLY.currency,
    ),
    isDisabled: cta.isCtaDisabled || !plan,
    start: cta.onGetStarted,
  };
}
