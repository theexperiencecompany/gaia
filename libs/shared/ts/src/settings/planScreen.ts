import type { UserSubscriptionStatus } from "../api/generated";
import { formatDate } from "../utils/dateUtils";
import { formatMoney } from "../utils/money";

/** What a person can do about their plan from the phone. */
export type PlanAction =
  | { kind: "apple"; label: string }
  | { kind: "cancel-web"; label: string; keepsProUntil: string | null };

/** The plan as the phone app words it. A plan bought on the web never shows its price there: store rules. */
export interface PlanScreen {
  /** What the settings row shows beside "Plan". */
  summary: string;
  title: string;
  lines: readonly string[];
  /** Someone has to act for Pro to stay or come back. */
  problem: string | null;
  actions: readonly PlanAction[];
}

type Subscription = NonNullable<UserSubscriptionStatus["latest_subscription"]>;

const PRO = "GAIA Pro";
const ON_THE_WEB = "Card and invoices live where you subscribed, on the web.";
const KEEP_UNTIL = "You keep everything until then.";
const FIX_WITH_APPLE: PlanAction = { kind: "apple", label: "Fix payment" };

const INCLUDED: PlanScreen = {
  summary: "Included",
  title: "Everything is included",
  lines: ["Your server includes everything."],
  problem: null,
  actions: [],
};

const NOT_SUBSCRIBED: PlanScreen = {
  summary: "Not subscribed",
  title: PRO,
  lines: ["You'll need GAIA Pro to chat."],
  problem: null,
  actions: [],
};

const ended = (line: string): PlanScreen => ({
  summary: "Not subscribed",
  title: `${PRO} has ended`,
  lines: [line],
  problem: null,
  actions: [],
});

const dayOf = (date: string | null | undefined): string | null =>
  date ? formatDate(date) : null;

function applePrice(status: UserSubscriptionStatus): string | null {
  if (!status.price) return null;
  const { amount, currency, billing_cycle } = status.price;
  const period = billing_cycle === "yearly" ? "year" : "month";
  return `${formatMoney(amount, currency)} a ${period}.`;
}

function activeWithApple(
  status: UserSubscriptionStatus,
  subscription: Subscription,
): PlanScreen {
  const keptUntil = dayOf(subscription.grace_until);
  if (keptUntil)
    return {
      summary: "Payment problem",
      title: PRO,
      lines: [
        `GAIA stays on until ${keptUntil}. Update your payment method to keep it.`,
      ],
      problem: "Apple couldn't take your last payment.",
      actions: [FIX_WITH_APPLE],
    };

  const day = dayOf(subscription.next_billing_date);
  if (subscription.cancel_at_next_billing_date)
    return {
      summary: day ? `Ends ${day}` : "Ending",
      title: PRO,
      lines: [
        day ? `Ends ${day}. ${KEEP_UNTIL}` : "It won't renew.",
        "Bought with Apple.",
      ],
      problem: null,
      actions: [{ kind: "apple", label: "Turn renewal back on" }],
    };

  const renewal = [applePrice(status), day && `Renews ${day}.`]
    .filter(Boolean)
    .join(" ");
  const nextCycle =
    status.next_billing_cycle === "yearly" ? "Yearly" : "Monthly";
  const change =
    status.next_billing_cycle && day ? `${nextCycle} starts on ${day}.` : null;
  return {
    summary: PRO,
    title: PRO,
    lines: [renewal, change, "Bought with Apple."].filter(
      (line): line is string => Boolean(line),
    ),
    problem: null,
    actions: [{ kind: "apple", label: "Change or cancel" }],
  };
}

function activeOnTheWeb(subscription: Subscription): PlanScreen {
  const day = dayOf(subscription.next_billing_date);
  if (subscription.cancel_at_next_billing_date)
    return {
      summary: day ? `Ends ${day}` : "Ending",
      title: PRO,
      lines: [
        day ? `Ends ${day}. ${KEEP_UNTIL}` : "It won't renew.",
        ON_THE_WEB,
      ],
      problem: null,
      actions: [],
    };
  return {
    summary: PRO,
    title: PRO,
    lines: [
      day ? `Bought on the web. Renews ${day}.` : "Bought on the web.",
      ON_THE_WEB,
    ],
    problem: null,
    actions: [
      { kind: "cancel-web", label: "Cancel renewal", keepsProUntil: day },
    ],
  };
}

function lapsed(
  status: UserSubscriptionStatus,
  subscription: Subscription,
): PlanScreen {
  const isApple = status.seller === "apple";
  switch (subscription.status) {
    case "on_hold":
    case "failed":
      return {
        summary: "Payment problem",
        title: `${PRO} is paused`,
        lines: [
          isApple
            ? "Fix it and everything picks up where it stopped."
            : "Fix it where you subscribed, on the web, and everything picks up where it stopped.",
        ],
        problem: isApple
          ? "Apple couldn't take your payment."
          : "Your last payment didn't go through.",
        actions: isApple ? [FIX_WITH_APPLE] : [],
      };
    case "cancelled":
      return ended(
        isApple
          ? "Apple refunded your last payment."
          : "Your subscription was cancelled.",
      );
    case "expired":
      return ended("Your subscription ran out. Everything you set up is kept.");
    default:
      return NOT_SUBSCRIBED;
  }
}

/** Say what someone's plan is, what is wrong with it and what they can do, from the server's status. */
export function planScreen(status: UserSubscriptionStatus): PlanScreen {
  const active = status.subscription;
  if (!active) {
    // Pro with no subscription is a server that sells nothing: a self-hosted one.
    if (status.plan_type === "pro") return INCLUDED;
    const latest = status.latest_subscription;
    return latest ? lapsed(status, latest) : NOT_SUBSCRIBED;
  }
  const screen =
    status.seller === "apple"
      ? activeWithApple(status, active)
      : activeOnTheWeb(active);
  if (!status.also_paying) return screen;
  return {
    ...screen,
    problem: "You're paying for GAIA twice.",
    lines: ["Once with Apple, once on the web. You only need one."],
    actions: [
      { kind: "apple", label: "End the Apple one" },
      {
        kind: "cancel-web",
        label: "End the web one",
        keepsProUntil: null,
      },
    ],
  };
}
