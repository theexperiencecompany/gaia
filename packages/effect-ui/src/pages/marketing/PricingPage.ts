import type { View } from "@effect/ui";
import { Component, Mount, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Queue, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  GetMarketingCurrentUser,
  type MarketingCurrentUser,
} from "./currentUser";
import { ComparisonGrid, TICK_PATH } from "./pricingComparison";
import {
  billingView,
  formatWholeMajor,
  formatWholeOrCents,
  getDailyPrice,
  type PlanViewerState,
  type PricingCard,
  PricingPlanSchema,
  planViewerState,
} from "./pricingPlans";

/**
 * `/pricing`, ported 1:1 from
 * apps/web/src/features/pricing/components/{PricingPage,BillingPeriodTabs,
 * PricingCards,PricingCard,PricingCardHeader,PricingCardPrice,PricingCardCta,
 * PricingCardFeatures,EnterpriseCard,PlanFeature,FAQAccordion}.tsx and
 * ProDailyPriceHeading.tsx.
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
 * until the status lands. A visitor falls to "Subscribe", as before.
 *
 * The remaining gaps, all listed in the route report:
 *
 * - Checkout: the Pro CTA and the Enterprise contact button are painted
 *   controls with no handler. React opens the Dodo overlay through
 *   useDodoPayments and routes anonymous visitors to /login with a pending
 *   plan; this preview does neither.
 * - Analytics (`subscription:page_viewed`, `subscription:plan_viewed`) and the
 *   deployment `bills` flag are React-only.
 * - `next/image` is a plain `<img>` and `NumberFlow` / `TextMorph` are their
 *   resting text (see the page notes below).
 *
 * FinalSection stays React in the branch: it is landing chrome shared with
 * every marketing route, and its scroll animation is React state this preview
 * does not own.
 */

const FAQ_ITEM = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

const PricingProps = Schema.Struct({
  plans: Schema.Array(PricingPlanSchema),
  faqs: Schema.Array(FAQ_ITEM),
  /** `ADVERTISED_PRO_MONTHLY` from apps/web's shared pricing asset. */
  advertisedMonthly: Schema.Struct({
    amount: Schema.Number,
    currency: Schema.String,
  }),
});

export type PricingProps = typeof PricingProps.Type;

const PricingModel = Schema.Struct({
  isYearly: Schema.Boolean,
  openQuestion: Schema.NullOr(Schema.String),
  comparisonRevealed: Schema.Boolean,
});

export type PricingModel = typeof PricingModel.Type;

export const PricingMessage = UiSchema.TaggedEnum({
  SelectedBillingPeriod: { isYearly: Schema.Boolean },
  PressedQuestion: { question: Schema.String },
  RevealedComparison: {},
});

type PricingH = H<typeof PricingMessage.Type>;

const PRICING_SUBHEAD =
  "The cheapest hire you'll ever make, whether you're running a company or just trying to get through your week.";

// `grainTile` from apps/web/src/components/ui/GrainOverlay.tsx, inlined so the
// effect has no request or decode.
const GRAIN_TILE =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160' viewBox='0 0 160 160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='1' stitchTiles='stitch'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)'/%3E%3C/svg%3E\")";

// HeroUI `tabs({ radius: "full", size: "lg" })`: base `p-1`, tabList, then each
// tab. The selected pill is drawn on the tab button; React's cursor span is
// measured by JavaScript and is invisible until it runs, so the same box paints
// here without measurement.
const TAB_LIST =
  "relative flex p-1 h-fit gap-2 items-center flex-nowrap overflow-x-scroll scrollbar-hide bg-default-100 rounded-full";
const TAB_BUTTON =
  "z-0 w-full px-3 py-1 flex group relative justify-center items-center cursor-pointer transition-opacity tap-highlight-transparent data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-30 data-[hover-unselected=true]:opacity-disabled outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 h-9 text-medium rounded-full";
const TAB_SELECTED = "bg-background dark:bg-default shadow-small";
const TAB_CONTENT =
  "relative z-10 whitespace-nowrap transition-colors text-default-500 group-data-[selected=true]:text-default-foreground";

// `chip({ color: "primary", size: "sm", variant: "solid" })`.
const CHIP_PRIMARY =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-primary text-primary-foreground";
// `chip({ color: "success", size: "sm", variant: "flat" })`.
const CHIP_SUCCESS =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-success/20 text-success-700 dark:text-success";
// `chip({ color: "success", variant: "flat", className: "text-xs" })`, the
// header's Current Plan badge: size md, then the caller's text-xs.
const CHIP_CURRENT =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 rounded-full bg-success/20 text-success-700 dark:text-success text-xs";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";
const CHIP_CURRENT_CONTENT = "flex-1 text-inherit font-normal px-2";

// RaisedButton's cva base + size="default" + `className="w-full"`, merged by
// `cn`, with the dynamic-color utilities appended for `color="#00bbff"`.
const CTA_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl w-full hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";

// getContrastColor's black text for #00bbff, with the translucent border and
// the custom properties RaisedButton's hover and ::before utilities read.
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

// ---------------------------------------------------------------------------
// Subscription status
// ---------------------------------------------------------------------------

/** The subset of `GET /payments/subscription-status` the cards read. */
export const SubscriptionStatus = Schema.Struct({
  is_subscribed: Schema.Boolean,
  plan_type: Schema.optionalKey(Schema.NullOr(Schema.String)),
  current_plan: Schema.optionalKey(
    Schema.NullOr(Schema.Struct({ name: Schema.String })),
  ),
  subscription: Schema.optionalKey(
    Schema.NullOr(
      Schema.Struct({
        status: Schema.optionalKey(Schema.NullOr(Schema.String)),
      }),
    ),
  ),
});

export type SubscriptionStatus = typeof SubscriptionStatus.Type;

export class GetSubscriptionStatus extends Query.Service<GetSubscriptionStatus>()(
  "Marketing/GetSubscriptionStatus",
  {
    success: SubscriptionStatus,
    error: ApiError,
    // `subscriptionStatusQuery` goes stale after a minute.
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

type UserResult = AsyncResult.AsyncResult<MarketingCurrentUser, ApiError>;
type StatusResult = AsyncResult.AsyncResult<SubscriptionStatus, ApiError>;

/** `useIsSubscriptionStatusUnknown` keys off missing data, failure included. */
const statusOf = (result: StatusResult): SubscriptionStatus | undefined =>
  AsyncResult.match(result, {
    onInitial: () => undefined,
    onFailure: () => undefined,
    onSuccess: ({ value }) => value,
  });

const viewerStateOf = (
  user: UserResult,
  status: StatusResult,
  card: Extract<PricingCard, { kind: "priced" }>,
): PlanViewerState => {
  const signedIn = AsyncResult.match(user, {
    onInitial: () => false,
    onFailure: () => false,
    onSuccess: ({ value }) => value.user_id !== "",
  });
  if (!signedIn) {
    return planViewerState({
      isSubscriptionStatusUnknown: false,
      isCurrentPlan: false,
      hasActiveSubscription: false,
    });
  }

  const subscription = statusOf(status);
  if (subscription === undefined) {
    return planViewerState({
      isSubscriptionStatusUnknown: true,
      isCurrentPlan: false,
      hasActiveSubscription: false,
    });
  }

  return planViewerState({
    isSubscriptionStatusUnknown: false,
    isCurrentPlan: card.isPro
      ? subscription.plan_type === "pro"
      : subscription.current_plan?.name === card.name,
    hasActiveSubscription:
      subscription.is_subscribed === true &&
      subscription.subscription?.status === "active",
  });
};

// ---------------------------------------------------------------------------
// PlanFeature
// ---------------------------------------------------------------------------

// apps/web/src/config/botPlatforms.ts.
const BOT_PLATFORM_LABELS = {
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  imessage: "iMessage",
  slack: "Slack",
  discord: "Discord",
} as const;

type BotPlatform = keyof typeof BOT_PLATFORM_LABELS;

const BOT_PLATFORM_ICONS: Record<BotPlatform, string> = {
  telegram: "/images/icons/macos/telegram.webp",
  whatsapp: "/images/icons/macos/whatsapp.webp",
  imessage: "/images/icons/macos/imessage.webp",
  slack: "/images/icons/macos/slack.webp",
  discord: "/images/icons/macos/discord.webp",
};

const BOT_PLATFORMS: readonly BotPlatform[] = [
  "telegram",
  "whatsapp",
  "imessage",
  "slack",
  "discord",
];

const PLATFORM_BY_LABEL = new Map<string, BotPlatform>(
  BOT_PLATFORMS.map((platform) => [BOT_PLATFORM_LABELS[platform], platform]),
);

const PLATFORM_PATTERN = new RegExp(
  [...PLATFORM_BY_LABEL.keys()].join("|"),
  "g",
);

const SEPARATOR_ONLY = /^[\s,]*(?:&|and)?[\s,]*$/;

const FAN_ROTATIONS: Record<number, readonly string[]> = {
  1: ["rotate-0"],
  2: ["-rotate-6", "rotate-6"],
  3: ["-rotate-6", "rotate-0", "rotate-6"],
  4: ["-rotate-12", "-rotate-6", "rotate-6", "rotate-12"],
  5: ["-rotate-12", "-rotate-6", "rotate-0", "rotate-6", "rotate-12"],
};

const STACK_ORDER = ["z-[1]", "z-[2]", "z-[3]", "z-[4]", "z-[5]"];

interface PlatformRun {
  readonly platforms: BotPlatform[];
  readonly at: number;
}

function parseFeature(feature: string): {
  segments: string[];
  runs: PlatformRun[];
} {
  const segments: string[] = [];
  const runs: PlatformRun[] = [];
  let cursor = 0;

  for (const match of feature.matchAll(PLATFORM_PATTERN)) {
    const platform = PLATFORM_BY_LABEL.get(match[0]);
    if (platform === undefined || match.index === undefined) continue;

    const gap = feature.slice(cursor, match.index);
    const previous = runs.at(-1);
    if (previous !== undefined && SEPARATOR_ONLY.test(gap)) {
      previous.platforms.push(platform);
    } else {
      segments.push(gap);
      runs.push({ platforms: [platform], at: match.index });
    }
    cursor = match.index + match[0].length;
  }
  segments.push(feature.slice(cursor));

  return { segments, runs };
}

const PlatformIcons = (h: PricingH, platforms: readonly BotPlatform[]) => {
  const label = platforms
    .map((platform) => BOT_PLATFORM_LABELS[platform])
    .join(", ");

  if (platforms.length === 1) {
    const platform = platforms[0] as BotPlatform;
    return h.span
      .class("inline-flex items-center gap-1.5 whitespace-nowrap align-middle")
      .children(
        h.img
          .attr("src", BOT_PLATFORM_ICONS[platform])
          .attr("alt", "")
          .attr("width", "18")
          .attr("height", "18")
          .attr("aria-hidden", "true")
          .class("inline-block size-[18px] shrink-0 rounded-[5px]"),
        BOT_PLATFORM_LABELS[platform],
      );
  }

  return h.span
    .attr("role", "img")
    .attr("aria-label", label)
    .attr("title", label)
    .class(
      "-space-x-1 ml-1.5 inline-flex h-5 items-center align-middle leading-none",
    )
    .children(
      platforms.map((platform, index) =>
        h.span
          .key(platform)
          .class(
            `relative block size-5 ${FAN_ROTATIONS[platforms.length]?.[index] ?? "rotate-0"} ${STACK_ORDER[index] ?? "z-0"}`,
          )
          .children(
            h.img
              .attr("src", BOT_PLATFORM_ICONS[platform])
              .attr("alt", "")
              .attr("width", "256")
              .attr("height", "256")
              .attr("sizes", "48px")
              .attr("aria-hidden", "true")
              .class(
                "absolute inset-0 h-full w-full object-contain drop-shadow-[0_1px_2px_rgba(0,0,0,0.55)] transition hover:-translate-y-0.5 hover:scale-110",
              ),
          ),
      ),
    );
};

const PlanFeature = (h: PricingH, feature: string) => {
  const { segments, runs } = parseFeature(feature);

  if (runs.length === 0) {
    return h.span.class("whitespace-nowrap text-zinc-300").children(feature);
  }

  return h.span.class("text-zinc-300").children(
    segments[0] ?? "",
    runs.map((run, index) =>
      h.span
        .key(String(run.at))
        .children(PlatformIcons(h, run.platforms), segments[index + 1] ?? ""),
    ),
  );
};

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
        // 0.125em lower than bare text; the same padding keeps the row's
        // baseline where React's is.
        .style({
          lineHeight: "1",
          paddingTop: "0.125em",
          paddingBottom: "0.125em",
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
 * PricingCardCta: `getButtonText` and `isCtaDisabled` at rest. React also
 * locks the button while a checkout is in flight, which this preview never
 * starts, so only the plan state decides here.
 */
const PlanCta = (
  h: PricingH,
  options: { readonly label: string; readonly disabled: boolean },
) =>
  h.div
    .class("px-6 pb-4")
    .children(
      h.button
        .class(CTA_BUTTON)
        .style(CTA_STYLE)
        .disabled(options.disabled)
        .children(options.label),
    );

const ctaOf = (viewerState: PlanViewerState) => ({
  label:
    viewerState === "current"
      ? "Current Plan"
      : viewerState === "subscribedElsewhere"
        ? "Switch Plan"
        : viewerState === "unknown"
          ? "Checking your plan..."
          : "Subscribe",
  disabled: viewerState === "current" || viewerState === "unknown",
});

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

const PlanCard = (
  h: PricingH,
  card: PricingCard,
  viewerState: PlanViewerState,
) => {
  if (card.kind === "enterprise") {
    return h.div
      .class(CARD_SHELL)
      .children(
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
        PlanCta(h, { label: "Talk to the team", disabled: false }),
        PlanFeatures(h, card.features, "Includes:", false),
      );
  }

  return h.div
    .class(CARD_SHELL)
    .children(
      card.isPro ? ShineBorder(h) : null,
      PlanHeader(h, card.title, card.description, viewerState === "current"),
      PlanPrice(h, card),
      PlanCta(h, ctaOf(viewerState)),
      PlanFeatures(h, card.features, card.featuresHeading, card.isPro),
    );
};

const EmptyPlans = (h: PricingH) =>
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

// ---------------------------------------------------------------------------
// Billing period tabs
// ---------------------------------------------------------------------------

const TabButton = (
  h: PricingH,
  options: {
    readonly key: "monthly" | "yearly";
    readonly selected: boolean;
    readonly children: string | View.Content<typeof PricingMessage.Type, never>;
  },
) =>
  h.button
    .attr("data-key", options.key)
    .attr("data-selected", options.selected ? "true" : "false")
    .attr("data-slot", "tab")
    .attr("tabindex", options.selected ? "0" : "-1")
    .attr("id", `pricing-tab-${options.key}`)
    .attr("aria-selected", options.selected ? "true" : "false")
    .attr("role", "tab")
    .attr("type", "button")
    .class(`${TAB_BUTTON}${options.selected ? ` ${TAB_SELECTED}` : ""}`)
    .on(
      "click",
      PricingMessage.SelectedBillingPeriod({
        isYearly: options.key === "yearly",
      }),
    )
    .children(
      h.div
        .class(TAB_CONTENT)
        .attr("data-slot", "tabContent")
        .children(options.children),
    );

const BillingTabs = (
  h: PricingH,
  isYearly: boolean,
  savingsLabel: string | null,
) =>
  h.div
    .attr("data-slot", "base")
    .class("inline-flex")
    .attr("aria-label", "Billing period")
    .children(
      h.div
        .attr("data-slot", "tabList")
        .attr("role", "tablist")
        .attr("aria-orientation", "horizontal")
        .attr("aria-label", "Billing period")
        .class(TAB_LIST)
        .children(
          TabButton(h, {
            key: "monthly",
            selected: !isYearly,
            children: "Monthly",
          }),
          TabButton(h, {
            key: "yearly",
            selected: isYearly,
            children: h.div
              .class("flex items-center gap-2")
              .children(
                "Yearly",
                savingsLabel === null
                  ? null
                  : h.div
                      .class(CHIP_PRIMARY)
                      .children(
                        h.span.class(CHIP_CONTENT).children(savingsLabel),
                      ),
              ),
          }),
        ),
    );

// ---------------------------------------------------------------------------
// FAQ accordion
// ---------------------------------------------------------------------------

const ACCORDION = "px-2 w-full cursor-pointer p-0!";
const ACCORDION_TRIGGER =
  "flex py-4 w-full h-full gap-3 items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";

const AccordionChevron = (h: PricingH) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(
      h.path
        .attr("d", "M15.5 19l-7-7 7-7")
        .attr("stroke", "currentColor")
        .attr("stroke-linecap", "round")
        .attr("stroke-linejoin", "round")
        .attr("stroke-width", "1.5"),
    );

const FaqAccordionItem = (
  h: PricingH,
  faq: { readonly question: string; readonly answer: string },
  index: number,
  isOpen: boolean,
) => {
  const triggerId = `pricing-faq-trigger-${index}`;
  const regionId = `pricing-faq-region-${index}`;

  return h.div
    .attr("data-open", isOpen ? "true" : undefined)
    .attr("data-slot", "base")
    .attr("aria-label", faq.question)
    .children(
      h.h2
        .attr("data-open", isOpen ? "true" : undefined)
        .attr("data-slot", "heading")
        .class("font-normal")
        .children(
          h.button
            .attr("data-open", isOpen ? "true" : undefined)
            .attr("data-slot", "trigger")
            .attr("type", "button")
            .attr("tabindex", "0")
            .attr("id", triggerId)
            .attr("aria-expanded", isOpen ? "true" : "false")
            .attr("aria-controls", isOpen ? regionId : undefined)
            .class(ACCORDION_TRIGGER)
            .on(
              "click",
              PricingMessage.PressedQuestion({ question: faq.question }),
            )
            .children(
              h.div
                .class("flex-1 flex flex-col text-start cursor-pointer")
                .children(
                  h.span
                    .attr("data-open", isOpen ? "true" : undefined)
                    .attr("data-slot", "title")
                    .class("text-foreground text-lg sm:text-2xl")
                    .children(faq.question),
                ),
              h.span
                .attr("aria-hidden", "true")
                .attr("data-open", isOpen ? "true" : undefined)
                .attr("data-slot", "indicator")
                .class(ACCORDION_INDICATOR)
                .children(AccordionChevron(h)),
            ),
        ),
      h.section.children(
        h.div
          .attr("hidden", isOpen ? undefined : "true")
          .attr("data-open", isOpen ? "true" : undefined)
          .attr("data-slot", "content")
          .class(
            "py-2 text-base sm:text-xl max-w-full sm:max-w-[60%] text-foreground-500 font-light mb-6",
          )
          .attr("role", "region")
          .attr("id", regionId)
          .attr("aria-labelledby", triggerId)
          .children(h.span.class("select-text").children(faq.answer)),
      ),
    );
};

const PricingFaq = (
  h: PricingH,
  faqs: readonly { readonly question: string; readonly answer: string }[],
  openQuestion: string | null,
) => {
  const rows: View.Content<typeof PricingMessage.Type, never>[] = [];
  faqs.forEach((faq, index) => {
    rows.push(FaqAccordionItem(h, faq, index, openQuestion === faq.question));
    if (index < faqs.length - 1) {
      rows.push(
        h.hr
          .class("shrink-0 bg-divider border-none w-full h-divider")
          .attr("role", "separator"),
      );
    }
  });

  return h.div
    .class(
      "relative mb-10 w-full max-w-7xl overflow-hidden rounded-4xl bg-zinc-900/50 px-8 backdrop-blur-sm",
    )
    .children(
      h.div
        .class(
          "relative flex h-fit w-full items-center justify-center px-2 py-8 sm:px-4",
        )
        .children(
          h.div
            .class("relative z-1 w-full max-w-7xl px-0 py-4 sm:p-8")
            .children(
              h.div
                .class(
                  "mb-10 flex w-full flex-col items-start justify-center gap-3",
                )
                .children(
                  h.span
                    .class(
                      "font-serif text-4xl sm:text-5xl lg:text-7xl font-medium",
                    )
                    .children("FAQ"),
                ),
              h.div
                .class(ACCORDION)
                .attr("data-orientation", "vertical")
                .children(rows),
            ),
        ),
    );
};

// ---------------------------------------------------------------------------
// Comparison reveal
// ---------------------------------------------------------------------------

/** The scroll trigger LargeHeader's TextSoftBlurIn/SoftBlurInBlock wait for. */
export const WatchComparison = Mount.makeStream(
  "Pricing/WatchComparison",
  {},
  (node: HTMLElement) => {
    if (
      typeof window === "undefined" ||
      typeof IntersectionObserver === "undefined"
    ) {
      return Stream.succeed(true);
    }

    return Stream.callback<boolean>((queue) =>
      Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            let observer: IntersectionObserver | null = null;
            observer = new IntersectionObserver(
              ([entry]) => {
                if (entry?.isIntersecting !== true) return;
                observer?.disconnect();
                Queue.offerUnsafe(queue, true);
              },
              { threshold: 0.15 },
            );
            observer.observe(node);
            return observer;
          }),
          (observer) => Effect.sync(() => observer.disconnect()),
        );
        yield* Effect.never;
      }),
    );
  },
);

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
  }),

  update: {
    SelectedBillingPeriod: ($, { isYearly }) => $.evolve({ isYearly }),
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
    RevealedComparison: ($) => $.evolve({ comparisonRevealed: true }),
  },

  view: (h, model) => {
    const dailyPrice = getDailyPrice(h.props.advertisedMonthly.amount);
    const heroLine = `${formatWholeOrCents(dailyPrice, h.props.advertisedMonthly.currency)} a day to never do busywork again.`;
    const billing = billingView(h.props.plans, model.isYearly);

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
                            PlanCard(
                              h,
                              card,
                              card.kind === "priced"
                                ? viewerStateOf(
                                    h.queries.user,
                                    h.queries.subscription,
                                    card,
                                  )
                                : "available",
                            ).key(card.title),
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
  ]),
);
