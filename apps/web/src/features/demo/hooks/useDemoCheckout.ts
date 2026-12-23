"use client";

import { useRouter } from "next/navigation";
import {
  useCurrentUser,
  useIsGuest,
} from "@/features/auth/hooks/useCurrentUser";
import { ADVERTISED_PRO_MONTHLY } from "@/features/pricing/advertisedPrice";
import { GUEST_WELCOME_PATH } from "@/features/pricing/constants";
import { useGuestCheckout } from "@/features/pricing/hooks/useGuestCheckout";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { usePricingCardCta } from "@/features/pricing/hooks/usePricingCardCta";
import { useProMonthlyPlan } from "@/features/pricing/hooks/useProMonthlyPlan";
import { readGuestCheckout } from "@/features/pricing/lib/guestCheckout";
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
   * Opens Pro monthly checkout straight away, signed in or not (a guest makes
   * their account after paying); a subscriber goes to their chats.
   */
  start: () => Promise<void>;
}

/** Where a subscriber's "open GAIA" lands. */
const APP_HOME = "/c";

/** The demo's one call to action: the pricing card's checkout when signed in, guest checkout when not. */
export function useDemoCheckout(): DemoCheckout {
  const user = useCurrentUser();
  const isGuest = useIsGuest();
  const { plan } = useProMonthlyPlan();
  const router = useRouter();
  const { isPaid, isUnknown } = useIsPaid();
  const guest = useGuestCheckout();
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
  const dailyPrice = formatWholeOrCents(
    getDailyPrice(ADVERTISED_PRO_MONTHLY.amount),
    ADVERTISED_PRO_MONTHLY.currency,
  );

  if (!user?.user_id) {
    return {
      dailyPrice,
      // Until /me answers, this may be a subscriber: never sell to them twice.
      isDisabled: !isGuest || guest.isStarting,
      isSubscribed: false,
      start: () => guest.start("demo"),
    };
  }
  if (isPaid) {
    return {
      dailyPrice,
      isDisabled: false,
      isSubscribed: true,
      start: async () => router.push(APP_HOME),
    };
  }
  return {
    dailyPrice,
    isDisabled: cta.isCtaDisabled || !plan,
    isSubscribed: false,
    start: async () => {
      // Paid as a guest and not claimed yet: finish that, never charge twice.
      if (readGuestCheckout()?.status === "paid")
        router.push(GUEST_WELCOME_PATH);
      else await cta.onGetStarted();
    },
  };
}
