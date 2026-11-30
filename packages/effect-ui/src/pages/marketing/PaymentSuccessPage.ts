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
 * - The receipt is painted at its settled `complete` stage; the paper-feed
 *   animation, confetti burst and remembered-checkout preview plan are not
 *   ported.
 * - "Try again" is painted, not wired: it does not restart checkout through
 *   Dodo, and falls back to the pricing page as an anchor instead.
 * - `subscription:failed` and the page-view analytics are React-only.
 * - `next/image` is a plain `<img>` at the raw asset; the optimized 20px logo
 *   differs by a few hundred antialiased pixels until the host cutover.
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

const ReceiptPlan = Schema.Struct({
  amount: Schema.optionalKey(Schema.NullOr(Schema.Number)),
  currency: Schema.optionalKey(Schema.NullOr(Schema.String)),
  duration: Schema.optionalKey(Schema.NullOr(Schema.String)),
  name: Schema.optionalKey(Schema.String),
  plan_type: Schema.optionalKey(Schema.String),
});

const ReceiptSubscription = Schema.Struct({
  created_at: Schema.optionalKey(Schema.NullOr(Schema.String)),
  currency: Schema.optionalKey(Schema.NullOr(Schema.String)),
  dodo_subscription_id: Schema.optionalKey(Schema.NullOr(Schema.String)),
  next_billing_date: Schema.optionalKey(Schema.NullOr(Schema.String)),
  previous_billing_date: Schema.optionalKey(Schema.NullOr(Schema.String)),
  quantity: Schema.optionalKey(Schema.NullOr(Schema.Number)),
  recurring_pre_tax_amount: Schema.optionalKey(Schema.NullOr(Schema.Number)),
});

export const SubscriptionStatus = Schema.Struct({
  current_plan: Schema.optionalKey(Schema.NullOr(ReceiptPlan)),
  is_subscribed: Schema.Boolean,
  subscription: Schema.optionalKey(Schema.NullOr(ReceiptSubscription)),
});

export type SubscriptionStatus = typeof SubscriptionStatus.Type;

/** `subscriptionStatusQuery`: what the receipt's rows are read from. */
export class GetSubscriptionStatus extends Query.Service<GetSubscriptionStatus>()(
  "Marketing/GetSubscriptionStatus",
  {
    success: SubscriptionStatus,
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/payments/subscription-status",
          { method: "GET" },
          SubscriptionStatus,
        );
    }),
  );
}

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
                    subscriptionId === null
                      ? {}
                      : {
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
// Receipt
// ---------------------------------------------------------------------------

export type ReceiptDetails = {
  readonly planName: string | undefined;
  readonly amount: number | null;
  readonly currency: string | undefined;
  readonly billingPeriod: string | undefined;
  readonly nextBillingDate: string | null;
  readonly subscriptionRef: string | null;
  readonly purchasedAt: string | null;
  readonly quantity: number | undefined;
};

const displayPlanName = (plan: {
  readonly name?: string;
  readonly plan_type?: string;
}): string | undefined => (plan.plan_type === "pro" ? "GAIA" : plan.name);

/** `buildReceiptDetails`, minus the remembered-checkout preview plan. */
export const receiptDetails = (status: SubscriptionStatus): ReceiptDetails => {
  const plan = status.current_plan ?? null;
  const subscription = status.subscription ?? null;
  if (!status.is_subscribed) {
    return {
      planName: plan === null ? undefined : displayPlanName(plan),
      amount: plan?.amount ?? null,
      currency: plan?.currency ?? undefined,
      billingPeriod: plan?.duration ?? undefined,
      nextBillingDate: null,
      subscriptionRef: null,
      purchasedAt: null,
      quantity: undefined,
    };
  }
  return {
    planName: plan === null ? undefined : displayPlanName(plan),
    amount: subscription?.recurring_pre_tax_amount ?? plan?.amount ?? null,
    currency: subscription?.currency ?? plan?.currency ?? undefined,
    billingPeriod: plan?.duration ?? undefined,
    nextBillingDate: subscription?.next_billing_date ?? null,
    subscriptionRef: subscription?.dodo_subscription_id ?? null,
    purchasedAt:
      subscription?.previous_billing_date ?? subscription?.created_at ?? null,
    quantity: subscription?.quantity ?? undefined,
  };
};

const WELL_FORMED_CURRENCY = /^[A-Za-z]{3}$/;

/** `formatMoney` from `utils/money.ts`. */
const formatMoney = (amountMinor: number, currency: string): string => {
  const exponent = WELL_FORMED_CURRENCY.test(currency)
    ? (new Intl.NumberFormat("en-US", {
        style: "currency",
        currency,
      }).resolvedOptions().maximumFractionDigits ?? 2)
    : 2;
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    currencyDisplay: "narrowSymbol",
  }).format(amountMinor / 10 ** exponent);
};

const formatReceiptMoney = (
  amount: number,
  currency: string | undefined,
): string => {
  const code = currency || "USD";
  if (!WELL_FORMED_CURRENCY.test(code)) return `${amount / 100} ${code}`;
  return formatMoney(amount, code);
};

const formatReceiptDate = (value: string | null | undefined): string | null => {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString("en-US", {
    timeZone: "UTC",
    year: "numeric",
    month: "short",
    day: "numeric",
  });
};

const billingPeriodLabel = (billingPeriod: string | undefined): string => {
  if (billingPeriod === "yearly") return "Annual subscription";
  if (billingPeriod === "monthly") return "Monthly subscription";
  return "Subscription";
};

const billingCycleLabel = (
  billingPeriod: string | undefined,
): string | null => {
  if (billingPeriod === "yearly") return "Annual";
  if (billingPeriod === "monthly") return "Monthly";
  return null;
};

/** `ReceiptPrinterPaper`'s torn bottom edge, 40 teeth 4px deep. */
const RECEIPT_CLIP_PATH = (() => {
  const teeth = 40;
  const depth = 4;
  const points = Array.from({ length: teeth * 2 }, (_, index) => {
    const x = 100 - ((index + 1) * 100) / (teeth * 2);
    const y = index % 2 === 0 ? "100%" : `calc(100% - ${depth}px)`;
    return `${x}% ${y}`;
  });
  return `polygon(0px 0px, 100% 0px, 100% calc(100% - ${depth}px), ${points.join(", ")})`;
})();

/** Deterministic barcode bars from the subscription reference. */
const barcodeBars = (seed: string): readonly number[] => {
  const chars = seed.replace(/[^a-zA-Z0-9]/g, "") || "GAIA";
  return Array.from(chars, (char) => ((char.charCodeAt(0) * 7) % 3) + 1);
};

const CHECKMARK_CIRCLE_PATH =
  "M1.25 12C1.25 17.9371 6.06294 22.75 12 22.75C17.9371 22.75 22.75 17.9371 22.75 12C22.75 6.06294 17.9371 1.25 12 1.25C6.06294 1.25 1.25 6.06294 1.25 12ZM16.6757 8.26285C17.0828 8.63604 17.1103 9.26861 16.7372 9.67573L11.2372 15.6757C11.0528 15.8768 10.7944 15.9938 10.5217 15.9998C10.249 16.0057 9.98576 15.9 9.79289 15.7071L7.29289 13.2071C6.90237 12.8166 6.90237 12.1834 7.29289 11.7929C7.68342 11.4024 8.31658 11.4024 8.70711 11.7929L10.4686 13.5544L15.2628 8.32428C15.636 7.91716 16.2686 7.88966 16.6757 8.26285Z";

const MACHINE_CLASS =
  "relative isolate w-full overflow-hidden rounded-[var(--printer-radius)] bg-zinc-900 p-[var(--printer-inset)] pb-8 shadow-[0_20px_36px_-20px_color-mix(in_oklab,#18181b_55%,transparent),0_6px_14px_-8px_color-mix(in_oklab,#18181b_24%,transparent),inset_0_1px_0_color-mix(in_oklab,#fafafa_10%,transparent),inset_0_-1px_0_color-mix(in_oklab,#18181b_55%,transparent)] [--printer-inner-radius:calc(var(--printer-radius)_-_var(--printer-inset))] [--printer-inset:0.75rem] [--printer-radius:1.5rem] before:pointer-events-none before:absolute before:inset-0 before:z-0 before:rounded-[inherit] before:bg-[url('/textures/plastic-noise.svg')] before:bg-[length:180px_180px] before:bg-repeat before:opacity-30 before:mix-blend-multiply before:content-['']";
const SCREEN_CLASS =
  "relative z-10 isolate overflow-hidden rounded-[var(--printer-inner-radius)] bg-zinc-800 p-4 text-zinc-50 shadow-zinc-950/30 after:pointer-events-none after:absolute after:inset-0 after:z-20 after:rounded-[inherit] after:shadow-[inset_0_0_24px_4px_color-mix(in_oklab,#09090b_35%,transparent)] after:content-['']";
const OUTPUT_CLASS =
  "relative z-50 -mt-4 max-h-[32rem] w-[calc(80%+3rem)] max-w-full overflow-hidden px-6";
const PAPER_MOTION_CLASS =
  "relative isolate before:pointer-events-none before:absolute before:inset-x-3 before:top-3 before:bottom-4 before:z-0 before:rounded-sm before:shadow-[0_8px_24px_color-mix(in_oklab,#09090b_24%,transparent)] before:content-[''] after:pointer-events-none after:absolute after:right-[8%] after:bottom-0 after:left-[8%] after:z-0 after:h-3 after:translate-y-1.5 after:rounded-full after:bg-zinc-950/10 after:blur-lg after:content-['']";
const PAPER_CLASS =
  "relative z-10 min-h-80 bg-zinc-50 bg-[url('/textures/receipt-paper.svg')] bg-cover px-6 pt-7 pb-8 font-mono text-zinc-950 bg-blend-soft-light";

const ReceiptPrinter = (
  h: PaymentH,
  details: ReceiptDetails,
  customerEmail: string | undefined,
): PaymentContent => {
  const displayName = details.planName ?? "GAIA Pro";
  const nextBilling = formatReceiptDate(details.nextBillingDate);
  const purchased = formatReceiptDate(details.purchasedAt);
  const cycle = billingCycleLabel(details.billingPeriod);
  const price =
    details.amount === null
      ? null
      : formatReceiptMoney(details.amount, details.currency);
  const quantity = details.quantity ?? 1;
  const lineTotal =
    details.amount === null
      ? null
      : formatReceiptMoney(details.amount * quantity, details.currency);
  const bars =
    details.subscriptionRef === null
      ? null
      : barcodeBars(details.subscriptionRef);

  const machine = h.div.class(MACHINE_CLASS).children(
    h.div
      .class("relative z-10 flex h-8 items-start justify-between")
      .children(
        h.img
          .attr("alt", "GAIA")
          .attr("width", "100")
          .attr("height", "30")
          .attr("decoding", "async")
          .class("block")
          .attr("src", "/images/logos/text_w_logo_white.webp")
          .style({ color: "transparent", height: "20px", width: "auto" }),
      ),
    h.div.class(SCREEN_CLASS).children(
      h.div.class("relative z-10").children(
        h.div.class("space-y-4").children(
          h.div.children(
            h.p
              .class("text-sm font-semibold leading-snug text-zinc-100")
              .children(displayName),
            h.p
              .class("text-xs text-zinc-400")
              .children(billingPeriodLabel(details.billingPeriod)),
          ),
          price === null
            ? null
            : h.div
                .class("flex items-baseline justify-between")
                .children(
                  h.span.class("text-sm text-zinc-300").children("Total"),
                  h.strong
                    .class("text-base tracking-tight text-zinc-50")
                    .children(price),
                ),
          h.div.class("flex min-w-0 items-center gap-2").children(
            h.span
              .attr("aria-hidden", "true")
              .class("relative grid size-5 shrink-0 place-items-center")
              .children(
                h.span
                  .class(
                    "col-start-1 row-start-1 grid place-items-center text-emerald-400",
                  )
                  .children(
                    h.svg
                      .attr("xmlns", "http://www.w3.org/2000/svg")
                      .attr("width", "24")
                      .attr("height", "24")
                      .attr("viewBox", "0 0 24 24")
                      .attr("fill", "currentColor")
                      .attr("stroke", "none")
                      .attr("stroke-width", "0")
                      .attr("stroke-linecap", "round")
                      .attr("stroke-linejoin", "round")
                      .class("size-[18px]")
                      .children(h.path.attr("d", CHECKMARK_CIRCLE_PATH)),
                  ),
              ),
            h.div
              .attr("aria-live", "polite")
              .class("grid min-w-0 flex-1 items-center")
              .attr("role", "status")
              .children(
                h.div
                  .class(
                    "col-start-1 row-start-1 truncate font-medium text-xs leading-none text-zinc-400",
                  )
                  .children("Order complete"),
              ),
          ),
        ),
      ),
    ),
    h.div
      .attr("aria-hidden", "true")
      .class(
        "absolute inset-x-6 bottom-[var(--printer-inset)] z-40 h-2 rounded-[0.25rem] bg-zinc-950 shadow-inner shadow-zinc-950",
      ),
  );

  const paper = h.article
    .class(PAPER_CLASS)
    .style({ clipPath: RECEIPT_CLIP_PATH })
    .children(
      h.div
        .class("flex items-baseline justify-between gap-4 text-xs")
        .children(
          h.span.class("font-semibold tracking-[0.2em]").children("RECEIPT"),
          purchased === null
            ? null
            : h.span.class("opacity-60").children(purchased),
        ),
      customerEmail === undefined
        ? null
        : h.p.class("mt-1 truncate text-xs opacity-60").children(customerEmail),
      h.hr.class("my-3 border-dashed border-zinc-300"),
      h.dl
        .class("space-y-2")
        .children(
          h.div
            .class("flex justify-between gap-4 text-xs")
            .children(
              h.dt
                .class("min-w-0")
                .children(
                  h.span.class("font-medium").children(displayName),
                  cycle === null
                    ? null
                    : h.span.class("opacity-60").children(` (${cycle})`),
                  quantity > 1
                    ? h.span.class("opacity-60").children(` x${quantity}`)
                    : null,
                ),
              h.dd
                .class("shrink-0 text-right font-medium")
                .children(price ?? ""),
            ),
        ),
      h.hr.class("my-3 border-dashed border-zinc-300"),
      h.dl
        .class("space-y-2")
        .children(
          h.div
            .class("flex justify-between gap-4")
            .children(
              h.dt.class("pt-0.5 text-sm").children("Total"),
              h.dd
                .class("text-right text-lg tracking-tight")
                .children(lineTotal ?? ""),
            ),
          h.div
            .class("flex justify-between gap-4 text-xs")
            .children(
              h.dt.class("opacity-60").children("Billing"),
              h.dd
                .class("text-right font-medium")
                .children(billingPeriodLabel(details.billingPeriod)),
            ),
          nextBilling === null
            ? null
            : h.div
                .class("flex justify-between gap-4 text-xs")
                .children(
                  h.dt.class("opacity-60").children("Next charge"),
                  h.dd.class("text-right font-medium").children(nextBilling),
                ),
          h.div
            .class("flex justify-between gap-4 text-xs")
            .children(
              h.dt.class("opacity-60").children("Status"),
              h.dd.class("text-right font-medium").children("Active"),
            ),
          details.subscriptionRef === null
            ? null
            : h.div
                .class("flex justify-between gap-4 text-xs")
                .children(
                  h.dt.class("opacity-60").children("Ref"),
                  h.dd
                    .class("min-w-0 break-all text-right font-medium")
                    .children(details.subscriptionRef),
                ),
        ),
      h.hr.class("my-3 border-dashed border-zinc-300"),
      h.p
        .class("text-xs leading-relaxed opacity-70")
        .children("You're in. Everything's unlocked, welcome aboard!"),
      bars === null
        ? null
        : h.div
            .attr("aria-hidden", "true")
            .class("mt-5 flex h-12 items-stretch justify-center gap-[2px]")
            .children(
              bars.map((width) =>
                h.span.class("bg-zinc-950").style({ width: `${width}px` }),
              ),
            ),
    );

  return h.div.class("flex w-full flex-col items-center").children(
    h.section
      .attr("aria-label", "Receipt printer")
      .attr("data-stage", "complete")
      .class("relative isolate flex w-full max-w-sm flex-col items-center")
      .children(
        machine,
        h.div
          .class(OUTPUT_CLASS)
          .children(
            h.div
              .attr("aria-hidden", "true")
              .class(
                "pointer-events-none absolute inset-x-6 -top-1 z-20 h-2 bg-zinc-950/75 blur-[6px]",
              ),
            h.div
              .attr("aria-hidden", "false")
              .class(PAPER_MOTION_CLASS)
              .children(paper),
          ),
      ),
  );
};

const Spinner = (h: PaymentH): PaymentContent =>
  h.div
    .class(SPINNER_BASE)
    .attr("data-slot", "base")
    .children(
      h.div
        .class(SPINNER_WRAPPER)
        .children(h.i.class(SPINNER_CIRCLE_1), h.i.class(SPINNER_CIRCLE_2)),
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
    subscription: { query: GetSubscriptionStatus, args: () => ({}) },
  },
});

export const PaymentSuccessPageNoDeps = PaymentPageDef.make({
  init: () => ({ status: "verifying", errorMessage: null }),

  update: {
    Started: ($) =>
      $.run(VerifyPayment.make({ subscriptionId: $.props.subscriptionId })),
    Verified: ($) => $.evolve({ status: "success" }),
    Failed: ($, { message }) =>
      $.evolve({ status: "error", errorMessage: message }),
  },

  view: (h, model) =>
    h.div
      .class(PAGE)
      .onMount(VerifyOnMount().pipe(Mount.map(() => PaymentMessage.Started())))
      .children(
        Backdrop(h),
        model.status !== "error"
          ? h.div.class(CARD_FRAME).children(
              h.div.class(CARD).children(
                ...(model.status === "verifying"
                  ? [
                      Spinner(h),
                      h.h1
                        .class("mb-2 text-xl font-semibold text-white")
                        .children("Verifying payment"),
                      h.p
                        .class("text-balance text-sm font-light text-zinc-400")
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
              model.status === "success"
                ? h.div
                    .class("mt-6")
                    .children(
                      ReceiptPrinter(
                        h,
                        receiptDetails(
                          AsyncResult.isSuccess(h.queries.subscription)
                            ? h.queries.subscription.value
                            : { is_subscribed: false },
                        ),
                        AsyncResult.isSuccess(h.queries.user)
                          ? (h.queries.user.value.email ?? undefined)
                          : undefined,
                      ),
                    )
                : null,
            )
          : h.div.class(ERROR_CARD).children(
              h.div
                .class(
                  "mx-auto mb-5 flex size-16 items-center justify-center rounded-full bg-red-500/15",
                )
                .children(
                  UtilityIcon(h, "Alert02Icon", 24, "size-8 text-red-400"),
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
              h.div.class("flex flex-col gap-2").children(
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
  Component.provide([
    GetPaymentUser.layer,
    GetSubscriptionStatus.layer,
    VerifyPayment.layer,
  ]),
);
