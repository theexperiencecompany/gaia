import type { View } from "@effect/ui";
import type { PricingH } from "./pricing.types";
import { PricingMessage } from "./pricing.types";
import {
  CHIP_CONTENT,
  CHIP_PRIMARY,
  TAB_BUTTON,
  TAB_CONTENT,
  TAB_LIST,
  TAB_SELECTED,
} from "./pricingClasses";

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

export const BillingTabs = (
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
