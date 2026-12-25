import type {
  PlanResponse,
  UserSubscriptionStatus,
} from "@gaia/shared/api/generated";
import type { PurchasePhase } from "@gaia/shared/billing";
import type { StoreProduct } from "../store";

type Row = NonNullable<UserSubscriptionStatus["latest_subscription"]>;

/** How the store answers when the offer asks what it sells. */
export type StoreAnswer = "products" | "loading" | "nothing";

/** One made-up moment of someone's plan, and the screen it is seen on. */
export interface PlanState {
  label: string;
  screen: "plan" | "offer" | "notice";
  status: UserSubscriptionStatus;
  sells?: StoreAnswer;
  phase?: PurchasePhase;
}

const DAY_MS = 86_400_000;
const inDays = (days: number) =>
  new Date(Date.now() + days * DAY_MS).toISOString();

const NO_PLAN: UserSubscriptionStatus = {
  user_id: "preview",
  plan_type: "free",
  status: "pending",
  seller: null,
  also_paying: null,
  subscription: null,
  latest_subscription: null,
  current_plan: null,
  price: null,
  next_billing_cycle: null,
  days_remaining: null,
  is_subscribed: false,
  has_subscription: false,
  has_ever_subscribed: false,
  can_upgrade: true,
  can_downgrade: false,
};

function held(
  seller: "apple" | "dodo",
  subscription: Partial<Row> = {},
): UserSubscriptionStatus {
  const row: Row = {
    user_id: "preview",
    status: "active",
    next_billing_date: inDays(21),
    previous_billing_date: inDays(-9),
    created_at: inDays(-130),
    dodo_subscription_id: seller === "dodo" ? "sub_preview00000000" : null,
    ...subscription,
  };
  const isActive = row.status === "active";
  return {
    ...NO_PLAN,
    seller,
    plan_type: isActive ? "pro" : "free",
    has_ever_subscribed: true,
    subscription: isActive ? row : null,
    latest_subscription: row,
    price: { amount: 3399, currency: "USD", billing_cycle: "monthly" },
  };
}

const offer = (
  label: string,
  { sells = "products", phase }: Pick<PlanState, "sells" | "phase"> = {},
): PlanState => ({
  label,
  screen: "offer",
  status: NO_PLAN,
  sells,
  phase,
});

export const PLAN_STATES = {
  none: { label: "No plan", screen: "plan", status: NO_PLAN },
  web: { label: "Bought on the web", screen: "plan", status: held("dodo") },
  "web-cancelled": {
    label: "Bought on the web, cancelled",
    screen: "plan",
    status: held("dodo", { cancel_at_next_billing_date: true }),
  },
  "web-failed": {
    label: "Bought on the web, payment failed",
    screen: "plan",
    status: held("dodo", { status: "on_hold" }),
  },
  apple: {
    label: "Bought with Apple, renewing",
    screen: "plan",
    status: held("apple"),
  },
  "apple-cancelled": {
    label: "Bought with Apple, cancelled",
    screen: "plan",
    status: held("apple", { cancel_at_next_billing_date: true }),
  },
  "apple-grace": {
    label: "Bought with Apple, payment failed, still on",
    screen: "plan",
    status: held("apple", { grace_until: inDays(3) }),
  },
  "apple-failed": {
    label: "Bought with Apple, payment failed, off",
    screen: "plan",
    status: held("apple", { status: "on_hold" }),
  },
  "apple-ended": {
    label: "Bought with Apple, ended",
    screen: "plan",
    status: held("apple", { status: "expired" }),
  },
  "self-hosted": {
    label: "Self-hosted server",
    screen: "plan",
    status: { ...NO_PLAN, plan_type: "pro" },
    sells: "nothing",
  },
  "notice-none": {
    label: "Above the message box: no plan",
    screen: "notice",
    status: NO_PLAN,
  },
  "notice-failed": {
    label: "Above the message box: payment failed",
    screen: "notice",
    status: held("apple", { grace_until: inDays(3) }),
  },
  offer: offer("Offer: monthly and yearly"),
  "offer-back": {
    ...offer("Offer: someone coming back"),
    status: held("apple", { status: "expired" }),
  },
  "offer-loading": offer("Offer: loading", { sells: "loading" }),
  "offer-nothing": offer("Offer: the store has no products", {
    sells: "nothing",
  }),
  buying: offer("Buying", { phase: { name: "opening" } }),
  confirming: offer("Confirming", { phase: { name: "confirming" } }),
  unconfirmed: offer("Paid, GAIA not reached", {
    phase: { name: "unconfirmed" },
  }),
  waiting: offer("Waiting for approval", { phase: { name: "waiting" } }),
  declined: offer("Declined", { phase: { name: "failed", reason: "store" } }),
  unsure: offer("Perhaps charged", {
    phase: { name: "failed", reason: "unsure" },
  }),
  blocked: offer("Purchases turned off", {
    phase: { name: "failed", reason: "blocked" },
  }),
  "other-account": offer("Already bought on another account", {
    phase: { name: "other-account", account: "a***@example.com" },
  }),
  "already-pro": offer("Already has Pro", { phase: { name: "already-pro" } }),
  success: offer("Success", { phase: { name: "done" } }),
} satisfies Record<string, PlanState>;

const FEATURES = [
  "Inbox triage and drafted replies every morning",
  "Meeting briefs and reminders from your calendar",
  "Todos GAIA works on, not just tracks",
  "Workflows that run without you",
  "Remembers what you tell it, once",
];

const plan = (duration: "monthly" | "yearly"): PlanResponse => ({
  id: duration,
  dodo_product_id: duration,
  apple_product_id: duration,
  name: "Pro",
  plan_type: "pro",
  description: null,
  amount: 0,
  currency: "USD",
  duration,
  max_users: null,
  features: FEATURES,
  is_active: true,
  created_at: inDays(0),
  updated_at: inDays(0),
});

export const PREVIEW_PLANS = [plan("monthly"), plan("yearly")];

/** What the store would answer, in its own words: these prices are samples. */
export const PREVIEW_PRODUCTS: StoreProduct[] = [
  { id: "monthly", displayPrice: "$33.99", price: 33.99, currency: "USD" },
  { id: "yearly", displayPrice: "$339.99", price: 339.99, currency: "USD" },
];
