import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { HomeProps } from "./home.types";
import { HomeGlyph } from "./homeChatDemos";
import { HomePricingCards } from "./homePricing";
import type { PricingPlan } from "./pricingPlans";
import {
  billingSavingsLabel,
  formatWholeOrCents,
  getDailyPrice,
} from "./pricingPlans";

// ---------------------------------------------------------------------------
// Pricing
// ---------------------------------------------------------------------------

const TAB_LIST =
  "relative flex p-1 h-fit gap-2 items-center flex-nowrap overflow-x-scroll scrollbar-hide bg-default-100 rounded-full";
const TAB_BUTTON =
  "z-0 w-full px-3 py-1 flex group relative justify-center items-center cursor-pointer transition-opacity tap-highlight-transparent data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-30 data-[hover-unselected=true]:opacity-disabled outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 h-9 text-medium rounded-full";
const TAB_SELECTED = "bg-background dark:bg-default shadow-small";
const TAB_CONTENT =
  "relative z-10 whitespace-nowrap transition-colors text-default-500 group-data-[selected=true]:text-default-foreground";
const CHIP_PRIMARY =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-primary text-primary-foreground";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";

const BillingTabs = <M>(
  h: H<M>,
  savingsLabel: string | null,
): View.Content<M, never> =>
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
          h.button
            .attr("type", "button")
            .attr("role", "tab")
            .attr("data-key", "monthly")
            .attr("data-selected", "true")
            .attr("data-slot", "tab")
            .attr("tabindex", "0")
            .attr("id", "billing-tab-monthly")
            .attr("aria-selected", "true")
            .class(`${TAB_BUTTON} ${TAB_SELECTED}`)
            .children(
              h.div
                .attr("data-slot", "tabContent")
                .class(TAB_CONTENT)
                .children("Monthly"),
            ),
          h.button
            .attr("type", "button")
            .attr("role", "tab")
            .attr("data-key", "yearly")
            .attr("data-selected", "false")
            .attr("data-slot", "tab")
            .attr("tabindex", "-1")
            .attr("id", "billing-tab-yearly")
            .attr("aria-selected", "false")
            .class(TAB_BUTTON)
            .children(
              h.div
                .attr("data-slot", "tabContent")
                .class(TAB_CONTENT)
                .children(
                  savingsLabel === null
                    ? "Yearly"
                    : h.div
                        .class("flex items-center gap-2")
                        .children(
                          "Yearly",
                          h.div
                            .class(CHIP_PRIMARY)
                            .children(
                              h.span.class(CHIP_CONTENT).children(savingsLabel),
                            ),
                        ),
                ),
            ),
        ),
    );

export const PricingSection = <M>(
  h: H<M>,
  options: {
    readonly plans: readonly PricingPlan[];
    readonly advertisedMonthly: HomeProps["advertisedMonthly"];
  },
): View.Content<M, never> => {
  const dailyPrice = getDailyPrice(options.advertisedMonthly.amount);
  const headingLine = `${formatWholeOrCents(dailyPrice, options.advertisedMonthly.currency)} a day to never work again.`;

  return h.section
    .class("flex w-full flex-col items-center px-4 py-16 sm:px-6 sm:py-24")
    .children(
      h.div
        .class("flex max-w-(--breakpoint-xl) flex-col items-center text-center")
        .children(
          h.div
            .class("flex w-full gap-1 items-center justify-center")
            .children(
              h.div.class("text-primary uppercase mb-2").children("Pricing"),
            ),
          h.h2
            .class(
              "relative z-2 my-2 text-4xl font-medium sm:text-5xl md:text-7xl font-serif! text-center",
            )
            .children(headingLine),
          h.div
            .class(
              "max-w-(--breakpoint-md) text-base sm:text-xl text-zinc-400 font-light text-center",
            )
            .children("The cheapest hire you'll ever make."),
        ),
      h.div.class("mt-8 flex w-full flex-col items-center gap-6").children(
        BillingTabs(h, billingSavingsLabel(options.plans)),
        HomePricingCards(h, options.plans),
        h.a
          .attr("href", "/pricing")
          .class(
            "-my-1 flex items-center gap-1 py-1 text-sm text-zinc-400 transition hover:text-zinc-200",
          )
          .children(
            "Compare plans in detail",
            HomeGlyph(h, "ArrowRight02Icon", 16),
          ),
      ),
    );
};
