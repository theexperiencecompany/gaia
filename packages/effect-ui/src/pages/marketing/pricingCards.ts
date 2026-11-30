import type { PricingH } from "./pricing.types";
import { PricingMessage, type PricingModel } from "./pricing.types";
import {
  CHIP_CONTENT,
  CHIP_CURRENT,
  CHIP_CURRENT_CONTENT,
  CHIP_SUCCESS,
  CTA_BUTTON,
  CTA_STYLE,
} from "./pricingClasses";
import { TICK_PATH } from "./pricingComparison";
import { PlanFeature } from "./pricingFeatures";
import type { PlanViewerState, PricingCard } from "./pricingPlans";
import { formatWholeMajor } from "./pricingPlans";

// ---------------------------------------------------------------------------
// Cards
// ---------------------------------------------------------------------------

const Tick = (h: PricingH, className: string) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "15")
    .attr("height", "15")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(className)
    .children(h.path.attr("d", TICK_PATH).attr("fill", "currentColor"));

/** ShineBorder from apps/web/src/components/ui/shine-border.tsx. */
const ShineBorder = (h: PricingH) =>
  h.div
    .class(
      "pointer-events-none absolute inset-0 size-full rounded-[inherit] will-change-[background-position] motion-safe:animate-shine-border",
    )
    .attr(
      "style",
      "--border-width:1px;--duration:14s;background-image:radial-gradient(transparent,transparent, #00bbff,#A7F3FF,transparent,transparent);background-size:300% 300%;mask:linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0);-webkit-mask:linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0);-webkit-mask-composite:xor;mask-composite:exclude;padding:var(--border-width)",
    );

const PlanHeader = (
  h: PricingH,
  title: string,
  description: string | undefined,
  isCurrentPlan: boolean,
) =>
  h.div
    .class("flex flex-col gap-1.5 p-6 pb-4")
    .children(
      h.div
        .class("flex min-h-5 items-center gap-2")
        .children(
          h.span.class("text-2xl font-semibold").children(title),
          isCurrentPlan
            ? h.div
                .class(CHIP_CURRENT)
                .children(
                  h.span.class(CHIP_CURRENT_CONTENT).children("Current Plan"),
                )
            : null,
        ),
      h.p
        .class(
          "line-clamp-2 min-h-[2lh] text-sm font-light leading-relaxed text-zinc-400",
        )
        .children(description ?? "\u00A0"),
    );

/**
 * PricingCardPrice. NumberFlow renders its figure inside a custom element whose
 * own CSS pins `line-height: 1`; a span with the same text and that line-height
 * keeps the `min-h-18 items-baseline` row on the same baseline. TextMorph's
 * per-word spans are plain text here. Neither changes at rest.
 */
const PlanPrice = (
  h: PricingH,
  card: Extract<PricingCard, { kind: "priced" }>,
) => {
  const { price, currency } = card;
  const perMonth = formatWholeMajor(price.perMonthDollars, currency);

  return h.div.class("px-6 pb-5").children(
    h.div.class("flex min-h-18 items-baseline gap-2").children(
      h.span
        .class("text-5xl font-semibold tracking-tight")
        // NumberFlow's shadow CSS pins `line-height: 1` and pads each digit
        // by half the mask height (0.25em), which puts the host's baseline
        // 0.25em lower than bare text; the same padding keeps the row's
        // baseline where React's is.
        .style({
          lineHeight: "1",
          paddingTop: "0.25em",
          paddingBottom: "0.25em",
        })
        .children(perMonth),
      h.span.class("text-base font-normal text-zinc-400").children("/ month"),
    ),
    h.div
      .class("mt-1.5 flex min-h-6 items-center gap-2")
      .children(
        h.span
          .class("text-sm font-normal text-zinc-400")
          .children(price.priceSubLine),
        price.yearlyTotalDollars
          ? h.span
              .attr("aria-hidden", "true")
              .class("size-1 rounded-full bg-zinc-600")
          : null,
        price.yearlyTotalDollars
          ? h.span
              .class("text-sm font-normal text-zinc-400")
              .children(formatWholeMajor(price.yearlyTotalDollars, currency))
          : null,
        price.showSavings
          ? h.div
              .class(CHIP_SUCCESS)
              .children(
                h.span
                  .class(CHIP_CONTENT)
                  .children(`${price.monthsFree} months free`),
              )
          : null,
      ),
  );
};

/**
 * PricingCardCta: `getButtonText` and `isCtaDisabled`, plus the inline error
 * box and CheckoutConfirming that replace or sit above the button while a
 * checkout runs. Only the priced cards carry checkout; Enterprise's CTA is a
 * link to the prefilled contact form React routes to.
 */

/** A CTA either navigates or reports a press; a disabled one does neither. */
type PlanCtaAction =
  | { readonly kind: "link"; readonly href: string }
  | { readonly kind: "press"; readonly message: typeof PricingMessage.Type }
  | { readonly kind: "none" };

/** HeroUI `Spinner size="sm" color="current"`, as CheckoutConfirming draws it. */
const CheckoutSpinner = (h: PricingH) =>
  h.div
    .attr("aria-label", "Loading")
    .class("relative inline-flex flex-col gap-2 items-center justify-center")
    .children(
      h.div
        .class("relative flex w-5 h-5")
        .children(
          h.i.class(
            "absolute w-full h-full rounded-full border-2 border-b-current animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent",
          ),
          h.i.class(
            "absolute w-full h-full rounded-full border-2 border-b-current opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent",
          ),
        ),
    );

/** `CheckoutConfirming`: the overlay is gone, the webhook has not landed yet. */
const ConfirmingPayment = (h: PricingH) =>
  h.div
    .class(
      "flex flex-col items-center gap-3 rounded-2xl bg-zinc-800/50 p-5 text-center",
    )
    .children(
      CheckoutSpinner(h),
      h.p.class("text-sm font-normal").children("Confirming your payment…"),
    );

const PlanCta = (
  h: PricingH,
  options: {
    readonly label: string;
    readonly disabled: boolean;
    readonly action: PlanCtaAction;
    readonly error: string;
    readonly confirming: boolean;
  },
) => {
  const button =
    options.action.kind === "link"
      ? h.a
          .attr("href", options.action.href)
          .class(CTA_BUTTON)
          .style(CTA_STYLE)
          .children(options.label)
      : h.button
          .class(CTA_BUTTON)
          .style(CTA_STYLE)
          .disabled(options.disabled)
          .children(options.label);

  return h.div
    .class("px-6 pb-4")
    .children(
      options.error === ""
        ? null
        : h.div
            .class("mb-3 rounded-xl bg-red-500/10 p-3")
            .children(
              h.p.class("text-sm text-red-400").children(options.error),
            ),
      options.confirming
        ? ConfirmingPayment(h)
        : options.action.kind === "press"
          ? button.on("click", options.action.message)
          : button,
    );
};

const ctaOf = (
  viewerState: PlanViewerState,
  phase: PricingModel["checkoutPhase"],
) => {
  if (phase === "creating") {
    return { label: "Creating subscription...", disabled: true };
  }
  if (phase === "open") {
    return { label: "Checkout open", disabled: true };
  }
  return {
    label:
      viewerState === "current"
        ? "Current Plan"
        : viewerState === "subscribedElsewhere"
          ? "Switch Plan"
          : viewerState === "unknown"
            ? "Checking your plan..."
            : "Subscribe",
    disabled: viewerState === "current" || viewerState === "unknown",
  };
};

/** `ENTERPRISE_CONTACT_HREF` from PricingCards.tsx, template included. */
const ENTERPRISE_CONTACT_TEMPLATE = `Hey GAIA team,

We're looking at rolling GAIA out at work and wanted to reach out.

Company:
My role:
Team size this would cover:
What we'd want GAIA taking off our plates:
Tools our team lives in daily:
Deployment preference (cloud / private cloud / self host):
Compliance requirements (SOC 2, HIPAA, ISO, none):
Timeline to get live:
Anything else you should know:

Best way to reach me:

Happy to jump on a 20 minute call whenever works.`;

const ENTERPRISE_CONTACT_HREF =
  "/contact?type=support" +
  "&title=" +
  encodeURIComponent("Enterprise inquiry") +
  "&description=" +
  encodeURIComponent(ENTERPRISE_CONTACT_TEMPLATE);

/** Where React's router sends an anonymous press: the login route. */
const LOGIN_HREF = "/login?return_url=%2Fpricing";

const PlanFeatures = (
  h: PricingH,
  features: readonly string[],
  heading: string | undefined,
  isPro: boolean,
) =>
  h.div.class("flex flex-1 flex-col gap-2.5 px-6 pt-2 pb-5").children(
    heading === undefined
      ? null
      : h.span
          .class("mb-1 text-sm font-medium text-zinc-500")
          .children(heading),
    features.map((feature) =>
      h.div
        .key(feature)
        .class("flex items-start gap-3 text-sm font-light")
        .children(
          Tick(h, `mt-1 shrink-0 ${isPro ? "text-primary" : "text-zinc-500"}`),
          PlanFeature(h, feature),
        ),
    ),
  );

const CARD_SHELL =
  "relative flex h-full w-full flex-col overflow-hidden rounded-3xl bg-zinc-800/50 backdrop-blur-lg";

interface PlanCardInput {
  readonly viewerState: PlanViewerState;
  /** No session: the paid CTA is the login link React pushes to. */
  readonly anonymous: boolean;
  readonly phase: PricingModel["checkoutPhase"];
  readonly error: string;
  readonly billingCycle: "monthly" | "yearly";
}

export const PlanCard = (
  h: PricingH,
  card: PricingCard,
  input: PlanCardInput,
) => {
  const confirming = input.phase === "confirming";

  if (card.kind === "enterprise") {
    return h.div.class(CARD_SHELL).children(
      PlanHeader(h, card.title, card.description, false),
      h.div
        .class("px-6 pb-5")
        .children(
          h.div
            .class("flex min-h-18 items-baseline gap-2")
            .children(
              h.span
                .class("text-5xl font-semibold tracking-tight")
                .children("Custom"),
            ),
          h.div
            .class("mt-1.5 flex min-h-6 items-center gap-2")
            .children(
              h.span
                .class("text-sm font-normal text-zinc-400")
                .children("Priced around your team"),
            ),
        ),
      PlanCta(h, {
        label: "Talk to the team",
        disabled: false,
        action: { kind: "link", href: ENTERPRISE_CONTACT_HREF },
        error: "",
        confirming: false,
      }),
      PlanFeatures(h, card.features, "Includes:", false),
    );
  }

  const cta = ctaOf(input.viewerState, input.phase);
  const action: PlanCtaAction = cta.disabled
    ? { kind: "none" }
    : input.anonymous
      ? { kind: "link", href: LOGIN_HREF }
      : {
          kind: "press",
          message: PricingMessage.PressedSubscribe({
            billingCycle: input.billingCycle,
            viewerState: input.viewerState,
          }),
        };

  return h.div.class(CARD_SHELL).children(
    card.isPro ? ShineBorder(h) : null,
    PlanHeader(
      h,
      card.title,
      card.description,
      input.viewerState === "current",
    ),
    PlanPrice(h, card),
    PlanCta(h, {
      label: cta.label,
      disabled: cta.disabled,
      action,
      // React's one checkout store paints its error on every priced card.
      error: input.error,
      confirming,
    }),
    PlanFeatures(h, card.features, card.featuresHeading, card.isPro),
  );
};

export const EmptyPlans = (h: PricingH) =>
  h.div
    .class("grid w-full max-w-2xl grid-cols-2 gap-3")
    .children(
      h.div
        .class(
          "col-span-2 flex flex-col items-center justify-center rounded-2xl bg-gray-500/10 p-8",
        )
        .children(
          h.p
            .class("text-center text-gray-400")
            .children("No pricing plans available at the moment."),
        ),
    );
