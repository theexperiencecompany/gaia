import type { UserSubscriptionStatus } from "../api/generated";
import { formatDate } from "../utils/dateUtils";

/** One dated or named fact about what someone pays for. */
export interface PlanFact {
  label: string;
  value: string;
  detail?: string;
}

type Subscription = NonNullable<UserSubscriptionStatus["latest_subscription"]>;

const MS_PER_DAY = 1000 * 60 * 60 * 24;
/** Enough of a subscription's id for support to find it. */
const ID_SHOWN = 8;

const CYCLES = { monthly: "Monthly", yearly: "Yearly" } as const;

/** How soon a charge lands: "in 12 days", "tomorrow". */
export function chargeCountdown(
  date: string | null | undefined,
): string | null {
  if (!date) return null;
  const days = Math.ceil((new Date(date).getTime() - Date.now()) / MS_PER_DAY);
  if (days < 0) return "overdue";
  if (days === 0) return "due today";
  if (days === 1) return "tomorrow";
  return `in ${days} days`;
}

const dated = (
  label: string,
  date: string | null | undefined,
  detail?: string | null,
): PlanFact[] =>
  date
    ? [
        {
          label,
          value: formatDate(date, "medium"),
          ...(detail && { detail }),
        },
      ]
    : [];

function comingUp(subscription: Subscription): PlanFact[] {
  const { next_billing_date: day, grace_until: grace } = subscription;
  if (grace) return dated("Stays on until", grace);
  if (subscription.cancel_at_next_billing_date) return dated("Ends", day);
  return dated("Next payment", day, chargeCountdown(day));
}

/**
 * What the server knows about someone's billing beyond the plan screen's own
 * lines. No amounts: a plan bought on the web never shows its price in the app.
 */
export function planFacts(status: UserSubscriptionStatus): PlanFact[] {
  const active = status.subscription;
  const subscription = active ?? status.latest_subscription;
  if (!subscription) return [];
  const cycle = status.price?.billing_cycle ?? status.current_plan?.duration;
  const id = subscription.dodo_subscription_id;
  return [
    ...(active && cycle ? [{ label: "Billed", value: CYCLES[cycle] }] : []),
    ...(active ? comingUp(active) : []),
    ...dated("Last payment", subscription.previous_billing_date),
    ...dated("Subscribed since", subscription.created_at),
    ...dated("Cancelled on", subscription.cancelled_at),
    ...(id
      ? [
          {
            label: "Subscription ID",
            value: `…${id.slice(-ID_SHOWN)}`,
            detail: "For questions to support",
          },
        ]
      : []),
  ];
}
