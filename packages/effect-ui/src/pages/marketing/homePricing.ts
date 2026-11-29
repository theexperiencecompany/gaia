import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { TICK_PATH } from "./pricingComparison";
import {
  billingView,
  formatWholeMajor,
  type PricingCard,
  type PricingPlan,
} from "./pricingPlans";

/**
 * `PricingCards` for the home page, ported from
 * apps/web/src/features/pricing/components/PricingCards.tsx and its card
 * children. The home section passes `durationIsMonth` and `hideEnterprise`,
 * so one monthly Pro card renders and the yearly comparison is absent.
 *
 * The visitor state is React's anonymous state: no user, no subscription, so
 * the CTA reads "Subscribe". Sign-in state is a query the home preview does
 * not own, and the route gate captures the public page.
 */

const CARD_SHELL =
  "relative flex h-full w-full flex-col overflow-hidden rounded-3xl bg-zinc-800/50 backdrop-blur-lg";

const CHIP_SUCCESS =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-success/20 text-success-700 dark:text-success";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";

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

/** ShineBorder from apps/web/src/components/ui/shine-border.tsx. */
const ShineBorder = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(
      "pointer-events-none absolute inset-0 size-full rounded-[inherit] will-change-[background-position] motion-safe:animate-shine-border",
    )
    .attr(
      "style",
      "--border-width:1px;--duration:14s;background-image:radial-gradient(transparent,transparent, #00bbff,#A7F3FF,transparent,transparent);background-size:300% 300%;mask:linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0);-webkit-mask:linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0);-webkit-mask-composite:xor;mask-composite:exclude;padding:var(--border-width)",
    );

// apps/web/src/config/botPlatforms.ts, as the plan copy names them.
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

const PlatformIcons = <M>(
  h: H<M>,
  platforms: readonly BotPlatform[],
): View.Content<M, never> => {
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

const PlanFeature = <M>(h: H<M>, feature: string): View.Content<M, never> => {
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

const Tick = <M>(h: H<M>, className: string): View.Content<M, never> =>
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

const PlanHeader = <M>(
  h: H<M>,
  title: string,
  description: string | undefined,
): View.Content<M, never> =>
  h.div
    .class("flex flex-col gap-1.5 p-6 pb-4")
    .children(
      h.div
        .class("flex min-h-5 items-center gap-2")
        .children(h.span.class("text-2xl font-semibold").children(title)),
      h.p
        .class(
          "line-clamp-2 min-h-[2lh] text-sm font-light leading-relaxed text-zinc-400",
        )
        .children(description ?? "\u00A0"),
    );

const PlanPrice = <M>(
  h: H<M>,
  card: Extract<PricingCard, { kind: "priced" }>,
): View.Content<M, never> => {
  const { price, currency } = card;
  const perMonth = formatWholeMajor(price.perMonthDollars, currency);

  return h.div.class("px-6 pb-5").children(
    h.div.class("flex min-h-18 items-baseline gap-2").children(
      h.span
        .class("text-5xl font-semibold tracking-tight")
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

const PlanFeatures = <M>(
  h: H<M>,
  features: readonly string[],
  heading: string,
  isPro: boolean,
): View.Content<M, never> =>
  h.div.class("flex flex-1 flex-col gap-2.5 px-6 pt-2 pb-5").children(
    h.span.class("mb-1 text-sm font-medium text-zinc-500").children(heading),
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

const PlanCard = <M>(
  h: H<M>,
  card: Extract<PricingCard, { kind: "priced" }>,
): View.Content<M, never> =>
  h.div
    .key(card.title)
    .class(CARD_SHELL)
    .children(
      card.isPro ? ShineBorder(h) : null,
      PlanHeader(h, card.title, card.description),
      PlanPrice(h, card),
      h.div
        .class("px-6 pb-4")
        .children(
          h.button.class(CTA_BUTTON).style(CTA_STYLE).children("Subscribe"),
        ),
      PlanFeatures(h, card.features, card.featuresHeading, card.isPro),
    );

/**
 * The block `PricingCards` renders for one billing period. The home section
 * shows the monthly Pro card, so the tier count is one and the wrapper takes
 * `max-w-sm` with a single column at `sm`.
 */
export const HomePricingCards = <M>(
  h: H<M>,
  plans: readonly PricingPlan[],
): View.Content<M, never> => {
  const billing = billingView(plans, false);

  if (billing.cards.length === 0) {
    return h.div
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
  }

  return h.div
    .class(`mx-auto w-full ${billing.blockWidthClass}`)
    .children(
      h.div
        .class(`grid grid-cols-1 items-stretch gap-3 ${billing.gridColsClass}`)
        .children(
          billing.cards.map((card) =>
            card.kind === "priced" ? PlanCard(h, card) : null,
          ),
        ),
    );
};
