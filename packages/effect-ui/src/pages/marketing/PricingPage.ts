import { Component, Mount } from "@effect/ui";
import { Html, HtmlSubscription } from "@effect/ui/html";
import { NotifyToast } from "../../services/Toast";
import { GetMarketingCurrentUser } from "./currentUser";
import { CHECKOUT_EVENT, isCheckoutEventDetail } from "./dodoCheckout";
import { PricingMessage, PricingModel, PricingProps } from "./pricing.types";
import { EmptyPlans, PlanCard } from "./pricingCards";
import {
  ConfirmCheckout,
  StartProCheckout,
  SUBSCRIBED_ELSEWHERE,
} from "./pricingCheckout";
import { GRAIN_TILE, PRICING_SUBHEAD } from "./pricingClasses";
import { ComparisonGrid } from "./pricingComparison";
import { PricingFaq } from "./pricingFaq";
import { billingView, formatWholeOrCents, getDailyPrice } from "./pricingPlans";
import { WatchComparison } from "./pricingReveal";
import {
  GetSubscriptionStatus,
  signedInOf,
  viewerStateOf,
} from "./pricingSession";
import { BillingTabs } from "./pricingTabs";

/**
 * `/pricing`, ported 1:1 from
 * apps/web/src/features/pricing/components/{PricingPage,BillingPeriodTabs,
 * PricingCards,PricingCard,PricingCardHeader,PricingCardPrice,PricingCardCta,
 * PricingCardFeatures,EnterpriseCard,PlanFeature,FAQAccordion,CheckoutConfirming}.tsx
 * and ProDailyPriceHeading.tsx.
 *
 * The React page is server-rendered from `getPlansServer()` and re-reads the
 * same catalogue through React Query; this page takes that server response as
 * props, so both branches render one snapshot. Billing is local state, as it
 * is in React (`useState(false)`), and the FAQ accordion keeps its own
 * single-selection state.
 *
 * Plan viewer state is ported from the same two queries React reads:
 * `/user/me` for the session user and `/payments/subscription-status` for the
 * plan. A signed-in viewer sees "Current Plan" on the Pro card with a disabled
 * CTA, "Switch Plan" while subscribed elsewhere, and "Checking your plan..."
 * until the status lands. A visitor's CTA is the login link React pushes to.
 *
 * Checkout is ported from `usePricingCardCta`, `useDodoPayments` and
 * `checkoutOverlayStore`: the Pro CTA mints a Dodo session, opens the same
 * overlay the React page opens, and follows the SDK's own events. A redirect
 * or a close after the pay button was pressed turns into React's "Confirming
 * your payment…" state while the subscription status is polled, and the status
 * query is invalidated when the poll settles. Failures raise the same toast
 * and the same inline box React shows.
 *
 * The remaining gaps, all listed in the route report:
 *
 * - Analytics (`subscription:page_viewed`, `subscription:plan_viewed`) and the
 *   deployment `bills` flag are React-only; the branch already gates the route.
 * - `next/image` is a plain `<img>` and `NumberFlow` / `TextMorph` are their
 *   resting text (see the page notes below).
 * - An anonymous click goes to `/login?return_url=/pricing`; React also writes
 *   the plan id to `localStorage` so `useCheckoutResume` can reopen checkout
 *   straight after login, which needs a `dodo_product_id` this page's props do
 *   not carry.
 *
 * FinalSection stays React in the branch: it is landing chrome shared with
 * every marketing route, and its scroll animation is React state this preview
 * does not own.
 */

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

const PricingPageDef = Html.component({
  name: "MarketingPricingPage",
  props: PricingProps,
  model: PricingModel,
  message: PricingMessage,
  queries: {
    user: { query: GetMarketingCurrentUser, args: () => ({}) },
    subscription: { query: GetSubscriptionStatus, args: () => ({}) },
  },
});

export const PricingPageNoDeps = PricingPageDef.make({
  init: ($) => ({
    isYearly: false,
    openQuestion: $.props.faqs[0]?.question ?? null,
    comparisonRevealed: false,
    checkoutPhase: "idle",
    paymentAttempted: false,
    checkoutError: "",
  }),

  update: {
    SelectedBillingPeriod: ($, { isYearly }) => $.evolve({ isYearly }),
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
    RevealedComparison: ($) => $.evolve({ comparisonRevealed: true }),
    PressedSubscribe: ($, { billingCycle, viewerState }) => {
      // One overlay per page: a second card cannot start a parallel checkout.
      if ($.model.checkoutPhase !== "idle") return $.model;
      if (viewerState === "subscribedElsewhere") {
        return $.run(
          NotifyToast.make({ kind: "info", message: SUBSCRIBED_ELSEWHERE }),
        );
      }
      return $.evolve({
        checkoutPhase: "creating",
        paymentAttempted: false,
        checkoutError: "",
      }).run(StartProCheckout.make({ billingCycle }));
    },
    StartedCheckout: ($) => $.evolve({ checkoutPhase: "open" }),
    CheckoutEventReceived: ($, { eventType }) => {
      switch (eventType) {
        case "checkout.pay_button_clicked":
        case "checkout.redirect_requested":
          return $.evolve({ paymentAttempted: true });
        case "checkout.redirect":
          // Dodo only redirects once the charge exists; the webhook that
          // makes it a subscription is what the poll waits for.
          if ($.model.checkoutPhase !== "open") return $.model;
          return $.evolve({ checkoutPhase: "confirming" }).run(
            ConfirmCheckout.make({ dismissed: false }),
          );
        case "checkout.closed":
          if ($.model.checkoutPhase !== "open") return $.model;
          // A close before pay was pressed is the user backing out.
          if (!$.model.paymentAttempted) {
            return $.evolve({ checkoutPhase: "idle" });
          }
          return $.evolve({ checkoutPhase: "confirming" }).run(
            ConfirmCheckout.make({ dismissed: true }),
          );
        case "checkout.error":
          return $.evolve({
            checkoutPhase: "idle",
            paymentAttempted: false,
            checkoutError: "Checkout failed. Please try again.",
          });
        case "checkout.link_expired":
          return $.evolve({
            checkoutPhase: "idle",
            paymentAttempted: false,
            checkoutError: "That checkout link expired. Please try again.",
          });
        default:
          return $.model;
      }
    },
    CheckoutFailed: ($, { message }) =>
      $.evolve({
        checkoutPhase: "idle",
        paymentAttempted: false,
        checkoutError: message,
      }),
    CheckoutConfirmed: ($) =>
      $.evolve({
        checkoutPhase: "idle",
        paymentAttempted: false,
        checkoutError: "",
      }),
    CheckoutUnconfirmed: ($) =>
      $.evolve({ checkoutPhase: "idle", paymentAttempted: false }),
  },

  subscriptions: () => [
    HtmlSubscription.onCustomEvent(CHECKOUT_EVENT, ({ detail }) =>
      isCheckoutEventDetail(detail)
        ? PricingMessage.CheckoutEventReceived({
            eventType: detail.event_type,
          })
        : undefined,
    ),
  ],

  view: (h, model) => {
    const dailyPrice = getDailyPrice(h.props.advertisedMonthly.amount);
    const heroLine = `${formatWholeOrCents(dailyPrice, h.props.advertisedMonthly.currency)} a day to never do busywork again.`;
    const billing = billingView(h.props.plans, model.isYearly);
    const anonymous = !signedInOf(h.queries.user);
    const billingCycle = model.isYearly ? "yearly" : "monthly";

    return h.div.class("contents").children(
      h.div.class("absolute inset-0 top-0 z-0 h-[90vh] w-full").children(
        h.img
          .attr("src", "/images/wallpapers/glowing_doorway.webp")
          .attr("alt", "GAIA Pricing page Wallpaper")
          .attr("width", "1199")
          .attr("height", "675")
          .attr("sizes", "100vw")
          .class(
            "absolute inset-0 aspect-video h-full w-full object-cover object-bottom opacity-80",
          ),
        // GrainOverlay variant="photo" with className="opacity-[0.34]".
        h.div
          .attr("aria-hidden", "true")
          .class("pointer-events-none absolute inset-0 opacity-[0.34]")
          .attr("style", `background-image:${GRAIN_TILE}`),
        h.div.class(
          "pointer-events-none absolute inset-x-0 bottom-0 h-[40vh] bg-linear-to-t from-background via-background to-transparent",
        ),
      ),
      h.div
        .class(
          "relative z-1 flex w-full flex-col items-center gap-2 px-4 sm:px-6 lg:px-8",
        )
        .children(
          h.div
            .class(
              "flex w-full flex-col items-center justify-center gap-3 text-white",
            )
            .children(
              h.h1
                .class(
                  "font-serif text-3xl sm:text-5xl lg:text-7xl font-normal text-center",
                )
                .children(heroLine),
              h.span
                .class(
                  "max-w-2xl text-center text-base sm:text-xl font-light text-zinc-100",
                )
                .children(PRICING_SUBHEAD),
            ),
          h.div
            .class(
              "mt-5 mb-20 flex w-full flex-col items-center gap-6 font-medium",
            )
            .children(
              BillingTabs(h, model.isYearly, billing.savingsLabel),
              h.props.plans.length === 0
                ? EmptyPlans(h)
                : h.div
                    .class(`mx-auto w-full ${billing.blockWidthClass}`)
                    .children(
                      h.div
                        .class(
                          `grid grid-cols-1 items-stretch gap-3 ${billing.gridColsClass}`,
                        )
                        .children(
                          billing.cards.map((card) =>
                            PlanCard(h, card, {
                              viewerState:
                                card.kind === "priced"
                                  ? viewerStateOf(
                                      h.queries.user,
                                      h.queries.subscription,
                                      card,
                                    )
                                  : "available",
                              anonymous,
                              phase: model.checkoutPhase,
                              error: model.checkoutError,
                              billingCycle,
                            }).key(card.title),
                          ),
                        ),
                    ),
            ),
          h.div
            .class("contents")
            .onMount(
              WatchComparison().pipe(
                Mount.map(() => PricingMessage.RevealedComparison()),
              ),
            )
            .children(ComparisonGrid(h, model.comparisonRevealed)),
          PricingFaq(h, h.props.faqs, model.openQuestion),
        ),
    );
  },
});

export const PricingPage = PricingPageNoDeps.pipe(
  Component.provide([
    GetMarketingCurrentUser.layer,
    GetSubscriptionStatus.layer,
    StartProCheckout.layer,
    ConfirmCheckout.layer,
    NotifyToast.layer,
  ]),
);

export { PricingMessage, PricingModel, PricingProps } from "./pricing.types";
export { ConfirmCheckout, StartProCheckout } from "./pricingCheckout";
export { WatchComparison } from "./pricingReveal";
export { GetSubscriptionStatus, SubscriptionStatus } from "./pricingSession";
