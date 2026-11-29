import type { View } from "@effect/ui";
import { Command, Component, Mount, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { UtilityIcon } from "./utilityIcons";

/**
 * `/payment/success`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/payment/success/page.tsx` and
 * `PaymentBackdrop.tsx`.
 *
 * The page has three frames and the React page paints one of them: "verifying"
 * while Dodo's confirmation is checked, then "success" or "error". Verification
 * is a command here, with the same retry schedule
 * (`verifyPaymentWithRetry`'s 2.5s / 4s / 5.5s steps inside a five-minute
 * budget) and the same two failure messages, so a returning buyer sees the same
 * thing on both branches.
 *
 * The gaps, all in the route report:
 * - The receipt (`PostPaymentReceipt`) and the confetti burst are not ported;
 *   a confirmed payment paints the welcome card without the receipt below it.
 * - "Try again" is painted, not wired: it does not restart checkout through
 *   Dodo, and falls back to the pricing page as an anchor instead.
 * - `subscription:failed` and the page-view analytics are React-only.
 * - `next/image` is a plain `<img>` at the same `src`, `width` and `height`.
 */

// ---------------------------------------------------------------------------
// Queries and commands
// ---------------------------------------------------------------------------

export const PaymentMessage = UiSchema.TaggedEnum({
  Started: {},
  Verified: {},
  Failed: { message: Schema.String },
});


const PaymentUser = Schema.Struct({
  user_id: Schema.String,
  email: Schema.optionalKey(Schema.NullOr(Schema.String)),
  onboarding: Schema.optionalKey(
    Schema.NullOr(Schema.Struct({ completed: Schema.Boolean })),
  ),
});

type PaymentUser = typeof PaymentUser.Type;

class GetPaymentUser extends Query.Service<GetPaymentUser>()(
  "Marketing/GetPaymentUser",
  {
    success: PaymentUser,
    error: ApiError,
    // `useCurrentUser` never restales: mutations patch its store instead.
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/user/me", { method: "GET" }, PaymentUser);
    }),
  );
}

const PaymentVerification = Schema.Struct({
  payment_completed: Schema.Boolean,
});

/** `CHECKOUT_CONFIRM_TOTAL_BUDGET_MS`. */
const CHECKOUT_CONFIRM_TOTAL_BUDGET_MS = 5 * 60_000;
const BASE_DELAY_MS = 2_500;
const DELAY_STEP_MS = 1_500;

/** `retryDelays`: 2.5s, then 4s, then 5.5s, clipped to the total budget. */
export function retryDelays(budgetMs: number): number[] {
  const delays: number[] = [];
  let spent = 0;
  while (spent < budgetMs) {
    const delay = Math.min(
      BASE_DELAY_MS + DELAY_STEP_MS * delays.length,
      budgetMs - spent,
    );
    delays.push(delay);
    spent += delay;
  }
  return delays;
}

export const VERIFY_DELAYS = retryDelays(CHECKOUT_CONFIRM_TOTAL_BUDGET_MS);

const MESSAGE_CONFIRMATION_TIMEOUT =
  "We haven't received your payment confirmation yet. You can try checking out again.";
const MESSAGE_VERIFICATION_ERROR =
  "We couldn't verify your payment. Please try checking out again.";

class VerifyPayment extends Command.Service<VerifyPayment>()(
  "Marketing/VerifyPayment",
  {
    args: { subscriptionId: Schema.NullOr(Schema.String) },
    success: PaymentMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ subscriptionId }) =>
        Effect.gen(function* () {
          let lastError: ApiError | null = null;
          let completed = false;

          for (let attempt = 0; attempt <= VERIFY_DELAYS.length; attempt++) {
            const result = yield* api
              .request(
                "/payments/verify-payment",
                {
                  method: "POST",
                  body: JSON.stringify(
                    subscriptionId === null ? {} : {
                      subscription_id: subscriptionId,
                    },
                  ),
                },
                PaymentVerification,
              )
              .pipe(
                Effect.map((value) => ({ ok: true as const, value })),
                Effect.catch((error) =>
                  Effect.succeed({ ok: false as const, error }),
                ),
              );

            if (result.ok) {
              lastError = null;
              if (result.value.payment_completed) {
                completed = true;
                break;
              }
            } else {
              lastError = result.error;
            }

            const delay = VERIFY_DELAYS[attempt];
            if (delay !== undefined) {
              yield* Effect.sleep(`${delay} millis`);
            }
          }

          if (completed) return PaymentMessage.Verified();
          return PaymentMessage.Failed({
            message:
              lastError === null
                ? MESSAGE_CONFIRMATION_TIMEOUT
                : MESSAGE_VERIFICATION_ERROR,
          });
        });
    }),
  );
}

const PaymentProps = Schema.Struct({
  /** Dodo's `?subscription_id=`, a hint the server verifies before trusting. */
  subscriptionId: Schema.NullOr(Schema.String),
});

export type PaymentProps = typeof PaymentProps.Type;

// ---------------------------------------------------------------------------
// Model
// ---------------------------------------------------------------------------

const PaymentModel = Schema.Struct({
  status: Schema.Literals(["verifying", "success", "error"]),
  errorMessage: Schema.NullOr(Schema.String),
});

export type PaymentModel = typeof PaymentModel.Type;

type PaymentH = H<typeof PaymentMessage.Type>;

type PaymentContent = View.Content<typeof PaymentMessage.Type, never>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

// `Spinner({ size: "lg", className: "mb-5" })`, colour primary.
const SPINNER_BASE =
  "relative inline-flex flex-col gap-2 items-center justify-center mb-5";
const SPINNER_WRAPPER = "relative flex w-10 h-10";
const SPINNER_CIRCLE_1 =
  "absolute w-full h-full rounded-full border-3 border-b-primary animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent";
const SPINNER_CIRCLE_2 =
  "absolute w-full h-full rounded-full border-3 border-b-primary opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent";

// `RaisedButton color="#00bbff" className="w-full"`.
const CTA_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl w-full hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";
const CTA_STYLE = {
  backgroundColor: "#00bbff",
  color: "#000000",
  borderColor: "rgba(0, 187, 255, 0.5)",
  "--hover-bg": "rgba(0, 187, 255, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(0, 187, 255, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

// `button({ variant: "flat", className: "w-full rounded-xl" })`.
const BUTTON_FLAT =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 data-[hover=true]:opacity-hover w-full rounded-xl";

const PAGE =
  "relative flex min-h-screen items-center justify-center px-4 pt-24 pb-16";
const BACKDROP =
  "pointer-events-none absolute inset-0 overflow-hidden bg-primary-bg";
const BACKDROP_IMAGE = "absolute inset-0 h-full w-full object-cover";
const BACKDROP_OVERLAY = "absolute inset-0 bg-primary-bg/15";
const CARD_FRAME = "relative z-10 mt-8 w-full max-w-sm";
const CARD = "rounded-3xl bg-zinc-900/60 p-8 text-center backdrop-blur-2xl";
const ERROR_CARD =
  "relative z-10 w-full max-w-md rounded-3xl bg-zinc-900/60 p-8 text-center backdrop-blur-2xl";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const Spinner = (h: PaymentH): PaymentContent =>
  h.div
    .class(SPINNER_BASE)
    .attr("data-slot", "base")
    .children(
      h.div
        .class(SPINNER_WRAPPER)
        .children(
          h.i.class(SPINNER_CIRCLE_1),
          h.i.class(SPINNER_CIRCLE_2),
        ),
    );

const Backdrop = (h: PaymentH): PaymentContent =>
  h.div
    .class(BACKDROP)
    .attr("aria-hidden", "true")
    .children(
      h.img
        .attr("src", "/images/wallpapers/bands_gradient_1.webp")
        .attr("alt", "")
        .attr("width", "1536")
        .attr("height", "1024")
        .attr("sizes", "100vw")
        .attr("fetchpriority", "high")
        .class(BACKDROP_IMAGE),
      h.div.class(BACKDROP_OVERLAY),
    );

/**
 * The verification command starts once, when the page mounts: React runs it
 * from an effect that a `hasVerified` ref guards against a second call.
 */
export const VerifyOnMount = Mount.makeStream(
  "MarketingPayment/VerifyOnMount",
  {},
  () => Stream.make(true),
);

const continueDestination = (
  result: AsyncResult.AsyncResult<PaymentUser, ApiError>,
): string =>
  AsyncResult.match(result, {
    onInitial: () => "/c",
    onFailure: () => "/c",
    onSuccess: ({ value }) =>
      value.onboarding !== undefined &&
      value.onboarding !== null &&
      !value.onboarding.completed
        ? "/onboarding"
        : "/c",
  });

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const PaymentPageDef = Html.component({
  name: "MarketingPaymentSuccessPage",
  props: PaymentProps,
  model: PaymentModel,
  message: PaymentMessage,
  queries: {
    user: { query: GetPaymentUser, args: () => ({}) },
  },
});

export const PaymentSuccessPageNoDeps = PaymentPageDef.make({
  init: () => ({ status: "verifying", errorMessage: null }),

  update: {
    Started: ($) =>
      $.run(
        VerifyPayment.make({ subscriptionId: $.props.subscriptionId }),
      ),
    Verified: ($) => $.evolve({ status: "success" }),
    Failed: ($, { message }) =>
      $.evolve({ status: "error", errorMessage: message }),
  },

  view: (h, model) =>
    h.div
      .class(PAGE)
      .onMount(
        VerifyOnMount().pipe(
          Mount.map(() => PaymentMessage.Started()),
        ),
      )
      .children(
        Backdrop(h),
        model.status !== "error"
          ? h.div
              .class(CARD_FRAME)
              .children(
                h.div
                  .class(CARD)
                  .children(
                    ...(model.status === "verifying"
                      ? [
                          Spinner(h),
                          h.h1
                            .class("mb-2 text-xl font-semibold text-white")
                            .children("Verifying payment"),
                          h.p
                            .class(
                              "text-balance text-sm font-light text-zinc-400",
                            )
                            .children(
                              "Hang tight while we confirm your payment with Dodo.",
                            ),
                        ]
                      : [
                          UtilityIcon(
                            h,
                            "CheckmarkCircle02Icon",
                            24,
                            "mx-auto mb-5 size-16 text-primary",
                          ),
                          h.h1
                            .class("mb-2 text-2xl font-semibold text-white")
                            .children("Welcome to GAIA"),
                          h.p
                            .class(
                              "mb-6 text-balance text-sm font-light text-zinc-400",
                            )
                            .children(
                              "You're all set, everything's unlocked. Let's go!",
                            ),
                          h.a
                            .attr("href", continueDestination(h.queries.user))
                            .class(CTA_BUTTON)
                            .style(CTA_STYLE)
                            .children(
                              "Continue to chat",
                              UtilityIcon(
                                h,
                                "CircleArrowRight02Icon",
                                24,
                                "size-4",
                              ),
                            ),
                        ]),
                  ),
              )
          : h.div
              .class(ERROR_CARD)
              .children(
                h.div
                  .class(
                    "mx-auto mb-5 flex size-16 items-center justify-center rounded-full bg-red-500/15",
                  )
                  .children(
                    UtilityIcon(
                      h,
                      "Alert02Icon",
                      24,
                      "size-8 text-red-400",
                    ),
                  ),
                h.h1
                  .class("mb-2 text-2xl font-semibold text-white")
                  .children("Payment not completed"),
                h.p
                  .class("mb-6 text-balance text-sm font-light text-zinc-400")
                  .children(
                    model.errorMessage ??
                      "Something went wrong with your payment.",
                  ),
                h.div
                  .class("flex flex-col gap-2")
                  .children(
                    h.a
                      .attr("href", "/pricing")
                      .class(CTA_BUTTON)
                      .style(CTA_STYLE)
                      .children(
                        "Try again",
                        UtilityIcon(h, "RedoIcon", 24, "size-4"),
                      ),
                    h.a
                      .attr("href", "/pricing")
                      .class(BUTTON_FLAT)
                      .children("Back to pricing"),
                  ),
              ),
      ),
});

export const PaymentSuccessPage = PaymentSuccessPageNoDeps.pipe(
  Component.provide([GetPaymentUser.layer, VerifyPayment.layer]),
);
