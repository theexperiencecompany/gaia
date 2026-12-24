import type {
  Plan,
  UserSubscriptionStatus,
} from "@/features/pricing/api/pricingApi";
import { formatWholeOrCents } from "@/features/pricing/utils/money";
import {
  type ChipColor,
  formatDate,
  getStatusColor,
  getStatusText,
} from "@/features/settings/utils/subscriptionSummary";

/** Where a buyer manages what they bought through Apple; on an Apple device it opens Settings. */
export const APPLE_SUBSCRIPTIONS_URL =
  "https://apps.apple.com/account/subscriptions";

const CYCLE_NOUN = { monthly: "month", yearly: "year" } as const;

interface AppleSubscriptionSummary {
  statusColor: ChipColor;
  statusText: string;
  /** What they pay Apple; null when Apple never told us or it has ended. */
  priceLine: string | null;
  explanation: string;
  canManageWithApple: boolean;
  hasEnded: boolean;
}

/** What the same plan costs on the web: "$30 a month"; null until the catalogue has it. */
function getWebPrice(plans: Plan[], cycle: Plan["duration"]): string | null {
  const plan = plans.find((p) => p.plan_type === "pro" && p.duration === cycle);
  if (!plan) return null;
  return `${formatWholeOrCents(plan.amount, plan.currency)} a ${CYCLE_NOUN[cycle]}`;
}

function getExplanation(
  status: UserSubscriptionStatus,
  webPrice: string | null,
): string {
  const subscription = status.subscription ?? status.latest_subscription;
  if (!status.is_subscribed) {
    return subscription?.status === "on_hold"
      ? "Apple couldn't take your last payment. Update your payment method with Apple to get Pro back."
      : "Your subscription through Apple has ended. You can subscribe here on the web.";
  }
  if (subscription?.grace_until) {
    return `Apple couldn't take your last payment. Update your payment method with Apple by ${formatDate(subscription.grace_until)} to keep Pro.`;
  }
  const until = subscription?.next_billing_date
    ? formatDate(subscription.next_billing_date)
    : "your period ends";
  if (status.also_paying === "dodo") {
    return "Managed by Apple. You also pay for GAIA here on the web, and you only need one. Turn off renewal with Apple, or cancel the web one below.";
  }
  const price = webPrice ? ` GAIA is ${webPrice} here on the web.` : "";
  return subscription?.cancel_at_next_billing_date
    ? `Managed by Apple. It won't renew: you keep GAIA until ${until}, then you can subscribe here.${price}`
    : `Managed by Apple.${price} To switch, turn off renewal with Apple, keep GAIA until ${until}, then subscribe here.`;
}

/** Everything the Apple plan page shows, derived in one place. */
export function getAppleSubscriptionSummary(
  status: UserSubscriptionStatus,
  plans: Plan[],
): AppleSubscriptionSummary {
  const subscription = status.subscription ?? status.latest_subscription;
  const state = subscription?.status ?? "unknown";
  const isEnding =
    status.is_subscribed && subscription?.cancel_at_next_billing_date === true;
  const hasEnded = state === "expired" || state === "cancelled";
  const price = status.price;

  return {
    statusColor: isEnding ? "warning" : getStatusColor(state),
    statusText: isEnding ? "Cancelling" : getStatusText(state),
    priceLine:
      price && !hasEnded
        ? `${formatWholeOrCents(price.amount, price.currency)} a ${CYCLE_NOUN[price.billing_cycle]}`
        : null,
    explanation: getExplanation(
      status,
      getWebPrice(plans, price?.billing_cycle ?? "monthly"),
    ),
    canManageWithApple: !hasEnded,
    hasEnded,
  };
}
