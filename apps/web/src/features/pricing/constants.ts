/** Months billed up front on an annual plan. */
export const MONTHS_PER_YEAR = 12;

/** The month a "per day" price divides by: a $30 month reads as $1 a day. */
export const DAYS_PER_BILLING_MONTH = 30;

/**
 * localStorage key holding the plan id a logged-out user chose before being
 * sent through OAuth signup. Written on the pricing click, read by the resume
 * hook + the auth redirect gates, cleared once the checkout attempt settles.
 */
export const PENDING_CHECKOUT_KEY = "gaia_pending_checkout_plan";

/**
 * Max age of a pending checkout. Bounds the localStorage footgun: a checkout
 * abandoned at the OAuth screen must not silently fire on a much later login.
 * Generous vs the seconds-long OAuth round-trip.
 */
export const PENDING_CHECKOUT_TTL_MS = 30 * 60 * 1000;

/**
 * localStorage key holding a checkout paid for (or started) before the visitor
 * had an account, with the token that claims it. No TTL: it may be the only
 * proof of a payment, so only a claim or the server's "not paid" clears it.
 */
export const GUEST_CHECKOUT_KEY = "gaia_guest_checkout";

/** Where Dodo returns a guest, and where the payment is claimed after sign-up. Mirrors GUEST_CHECKOUT_RETURN_PATH in apps/api payment_models.py. */
export const GUEST_WELCOME_PATH = "/welcome";

/**
 * localStorage key holding the last product id sent to checkout, so the payment
 * result page can restart checkout for the same plan via "Try Again".
 */
export const LAST_CHECKOUT_PRODUCT_KEY = "gaia_last_checkout_product";

/**
 * Which Dodo environment the embedded overlay talks to. Mirrors the API, which
 * derives `test_mode`/`live_mode` from `ENV` (see `DodoPaymentService.__init__`)
 * — an explicit `NEXT_PUBLIC_DODO_MODE` wins so a preview build can point at
 * test mode while `NODE_ENV` is already `production`.
 */
export const DODO_CHECKOUT_MODE: "test" | "live" =
  process.env.NEXT_PUBLIC_DODO_MODE === "live"
    ? "live"
    : process.env.NEXT_PUBLIC_DODO_MODE === "test"
      ? "test"
      : process.env.NODE_ENV === "production"
        ? "live"
        : "test";

/** Enterprise is quoted, not sold self-serve: the card carries a contact CTA
 * where Pro carries checkout, with a sub-line in each slot Pro fills so the
 * two cards stay level. */
export const ENTERPRISE_PRICE_SUB_LINE = "Priced around your team";
export const ENTERPRISE_CTA_COPY = "Talk to the team";

/**
 * The words every paid-only surface uses for a non-subscriber. Two audiences
 * hit the same wall for different reasons: someone whose subscription ran out
 * is being asked to come back, while a free user at the paid-only migration is
 * being told the rules changed. `has_ever_subscribed` is the only thing that
 * separates them, so the choice lives in one place — `paywallCopyFor`.
 */
export interface PaywallCopy {
  /** Modal heading and the settings plan line. */
  heading: string;
  /** One-line explanation under the heading. */
  body: string;
  /** Short button label wherever the action is offered. */
  cta: string;
  /** The modal's primary button, which names the plan. */
  subscribeCta: string;
  /** The quiet one-liner above the chat composer. */
  composer: string;
  /** Plan name shown where "GAIA Pro" would be. */
  planLabel: string;
  sidebarBody: (monthlyPrice: number) => string;
}

const LAPSED_PAYWALL_COPY: PaywallCopy = {
  heading: "Your subscription ended",
  body: "Pick up right where you left off.",
  cta: "Resubscribe",
  subscribeCta: "Resubscribe to GAIA Pro",
  composer:
    "Your subscription ended. Resubscribe to pick up where you left off.",
  planLabel: "Subscription ended",
  sidebarBody: (monthlyPrice) =>
    `Resubscribe for $${monthlyPrice} a month to pick up where you left off`,
};

const MIGRATION_PAYWALL_COPY: PaywallCopy = {
  heading: "GAIA is paid only",
  body: "Subscribe to GAIA Pro to keep chatting and running workflows.",
  cta: "Subscribe",
  subscribeCta: "Subscribe to GAIA Pro",
  composer: "GAIA is paid only right now, so you'll need a plan to chat.",
  planLabel: "Not subscribed",
  sidebarBody: (monthlyPrice) =>
    `GAIA is paid only right now. $${monthlyPrice} a month gets you all of it.`,
};

/** Unknown status reads as the migration audience — never as lapsed. */
export function paywallCopyFor(
  hasEverSubscribed: boolean | undefined,
): PaywallCopy {
  return hasEverSubscribed ? LAPSED_PAYWALL_COPY : MIGRATION_PAYWALL_COPY;
}

/** First gap between subscription-status polls while confirming a payment. */
export const CHECKOUT_CONFIRM_INITIAL_DELAY_MS = 1_000;

/** Each poll waits this much longer than the last, up to the cap. */
export const CHECKOUT_CONFIRM_BACKOFF_FACTOR = 1.5;

/** Ceiling on the gap between polls, so a slow webhook still gets checked often. */
export const CHECKOUT_CONFIRM_MAX_DELAY_MS = 8_000;

/**
 * How long the "Confirming your payment…" state waits before admitting the
 * webhook is late. Polling continues past this — only the copy changes.
 */
export const CHECKOUT_CONFIRM_VISIBLE_BUDGET_MS = 60_000;

/** Total time spent waiting for the webhook before giving up entirely. */
export const CHECKOUT_CONFIRM_TOTAL_BUDGET_MS = 5 * 60_000;

/**
 * How often a window sitting behind the paid-only wall re-reads the plan.
 *
 * The wall can be lifted from somewhere this window cannot see — most
 * plainly, the desktop popup hands the checkout to the user's browser — and
 * the subscription-status query neither expires on its own nor refetches on
 * focus. Only runs while a wall is actually up.
 */
export const PAYWALL_STATUS_POLL_MS = 15_000;

/**
 * How long a *dismissed* overlay is given before the plans come back.
 *
 * Closing the sheet is not paying: a completed checkout sends the browser to
 * Dodo's return URL, so an overlay that closed on us is a checkout the user
 * walked away from. The grace exists only for the rare charge that went
 * through without the redirect — long enough for a webhook already on its
 * way, short enough that changing your mind is not a five-minute sentence.
 */
export const CHECKOUT_DISMISS_CONFIRM_BUDGET_MS = 15_000;

/**
 * How long an opened overlay may go without Dodo saying it rendered. The
 * overlay is a transparent full-screen iframe until its page loads, so one
 * that never loads swallows every click with nothing on screen.
 */
export const CHECKOUT_OVERLAY_LOAD_TIMEOUT_MS = 20_000;

/** The overlay never rendered: closed for the user so the page is theirs again. */
export const CHECKOUT_NOT_LOADED_COPY =
  "Checkout didn't load. Check your connection and try again.";

/** A declined charge, in the overlay and on the return page alike. */
export const CHECKOUT_DECLINED_COPY = {
  heading: "That payment didn't go through.",
  body: "Nothing was charged. Try another card, or the same one again.",
} as const;
