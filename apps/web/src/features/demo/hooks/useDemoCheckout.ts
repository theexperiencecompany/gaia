"use client";

import { useRouter } from "next/navigation";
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
  /** A Pro subscriber has nothing to buy: the button opens GAIA instead. */
  isSubscribed: boolean;
  /**
   * Opens Pro monthly checkout: straight away when signed in, after sign-in
   * otherwise; a subscriber goes to their chats.
   */
  start: () => Promise<void>;
}

/** Where a subscriber's "open GAIA" lands. */
const APP_HOME = "/c";

/** The demo's one call to action, run through the pricing card's own checkout path. */
export function useDemoCheckout(): DemoCheckout {
  const user = useCurrentUser();
  const { plan } = useProMonthlyPlan();
  const router = useRouter();
  const { isPaid, isUnknown } = useIsPaid();
  const isSubscribed = !!user?.user_id && isPaid;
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
    // The pricing card disables itself for its own current plan; here that plan opens the app.
    isDisabled: isSubscribed ? false : cta.isCtaDisabled || !plan,
    isSubscribed,
    start: isSubscribed ? async () => router.push(APP_HOME) : cta.onGetStarted,
  };
}
