import { Command } from "@effect/ui";
import { Effect, Schema } from "effect";
import { Api } from "../../services/Api";
import { dispatchToast } from "../../services/Toast";
import { envelopeMessage } from "./apiErrorMessage";
import { closeCheckout, openCheckout } from "./dodoCheckout";
import { PricingMessage } from "./pricing.types";
import { GetSubscriptionStatus, SubscriptionStatus } from "./pricingSession";

// ---------------------------------------------------------------------------
// Checkout
// ---------------------------------------------------------------------------

/** `CreateSubscriptionResponse.payment_link`, the URL the overlay opens. */
const CheckoutSession = Schema.Struct({ payment_link: Schema.String });

/** The copy `usePricingCardCta` toasts when the plan is already taken. */
export const SUBSCRIBED_ELSEWHERE =
  "Please cancel your current subscription before subscribing to a different plan";

/** `pricingApi.createCheckoutSession`'s own failure copy. */
const CHECKOUT_START_FAILED = "Failed to start checkout";

/** `checkoutOverlayStore`'s polling, from `features/pricing/constants.ts`. */
const CONFIRM_INITIAL_DELAY_MS = 1_000;
const CONFIRM_BACKOFF_FACTOR = 1.5;
const CONFIRM_MAX_DELAY_MS = 8_000;
const CONFIRM_TOTAL_BUDGET_MS = 5 * 60_000;
const CONFIRM_DISMISS_BUDGET_MS = 15_000;

/**
 * `createCheckoutSession` then `openCheckoutOverlay`: mints the Dodo session
 * and opens the overlay over the page. The overlay's own events reach the
 * Model through `CHECKOUT_EVENT`; this Command only reports whether the
 * overlay opened. `source` rides to the server, which stamps
 * `payment:checkout_started` with it, as the React hook's does.
 */
export class StartProCheckout extends Command.Service<StartProCheckout>()(
  "Marketing/StartProCheckout",
  {
    args: { billingCycle: Schema.Literals(["monthly", "yearly"]) },
    success: PricingMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ billingCycle }) =>
        Effect.gen(function* () {
          const session = yield* api
            .request(
              "/payments/checkout-session",
              {
                method: "POST",
                body: JSON.stringify({
                  billing_cycle: billingCycle,
                  source: "pricing_card",
                }),
              },
              CheckoutSession,
            )
            .pipe(
              Effect.match({
                onSuccess: (value) => ({ ok: true as const, value }),
                onFailure: (error) => ({ ok: false as const, error }),
              }),
            );

          if (!session.ok) {
            const message = envelopeMessage(
              session.error,
              CHECKOUT_START_FAILED,
            );
            yield* dispatchToast({ kind: "error", message });
            return PricingMessage.CheckoutFailed({ message });
          }

          const opened = yield* Effect.tryPromise({
            try: () => openCheckout(session.value.payment_link),
            catch: (cause) =>
              cause instanceof Error ? cause.message : CHECKOUT_START_FAILED,
          }).pipe(
            Effect.match({
              onSuccess: () => ({ ok: true as const }),
              onFailure: (message) => ({ ok: false as const, message }),
            }),
          );

          if (!opened.ok) {
            yield* dispatchToast({ kind: "error", message: opened.message });
            return PricingMessage.CheckoutFailed({ message: opened.message });
          }
          return PricingMessage.StartedCheckout();
        });
    }),
  );
}

/**
 * `confirmPayment` from `checkoutOverlayStore`: the webhook is the only thing
 * that makes a subscription real, so the server's own status is polled until
 * it says the plan is Pro. A dismissed overlay gets the short grace React
 * gives it — closing the sheet is not paying — and the status query is
 * invalidated on either ending, so the card flips to Current Plan.
 */
export class ConfirmCheckout extends Command.Service<ConfirmCheckout>()(
  "Marketing/ConfirmCheckout",
  {
    args: { dismissed: Schema.Boolean },
    success: PricingMessage,
    invalidates: () => [GetSubscriptionStatus],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ dismissed }) =>
        Effect.gen(function* () {
          const budget = dismissed
            ? CONFIRM_DISMISS_BUDGET_MS
            : CONFIRM_TOTAL_BUDGET_MS;
          const startedAt = Date.now();
          let delay = CONFIRM_INITIAL_DELAY_MS;

          while (Date.now() - startedAt < budget) {
            const remaining = budget - (Date.now() - startedAt);
            yield* Effect.sleep(`${Math.min(delay, remaining)} millis`);

            const paid = yield* api
              .request(
                "/payments/subscription-status",
                { method: "GET" },
                SubscriptionStatus,
              )
              .pipe(
                Effect.map((status) => status.plan_type === "pro"),
                // A failed read is indistinguishable from "not yet active".
                Effect.orElseSucceed(() => false),
              );

            if (paid) {
              yield* Effect.sync(closeCheckout);
              return PricingMessage.CheckoutConfirmed();
            }
            delay = Math.min(
              Math.round(delay * CONFIRM_BACKOFF_FACTOR),
              CONFIRM_MAX_DELAY_MS,
            );
          }

          return PricingMessage.CheckoutUnconfirmed();
        });
    }),
  );
}
