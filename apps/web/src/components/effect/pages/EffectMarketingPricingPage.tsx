"use client";

import type { Component } from "@effect/ui";
import {
  PricingPage,
  type PricingProps,
} from "@heygaia/effect-ui/pages/marketing/PricingPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/**
 * The API rows the preview reads. `PlanResponse` carries timestamps and ids the
 * page never renders, so the adapter maps each row onto the Effect page's
 * props instead of passing the wire object through.
 */
export interface MarketingPlan {
  readonly name: string;
  readonly plan_type: "free" | "pro" | "enterprise";
  readonly description: string | null;
  readonly amount: number;
  readonly currency: string;
  readonly duration: "monthly" | "yearly";
  readonly features: readonly string[];
}

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingPricingPage({
  apiBaseUrl,
  plans,
  faqs,
  advertisedMonthly,
}: {
  apiBaseUrl: string;
  plans: readonly MarketingPlan[];
  faqs: PricingProps["faqs"];
  advertisedMonthly: PricingProps["advertisedMonthly"];
}) {
  const props = useMemo<Component.Props<typeof PricingPage>>(
    () => ({
      plans: plans.map((plan) => ({
        name: plan.name,
        plan_type: plan.plan_type,
        description: plan.description,
        amount: plan.amount,
        currency: plan.currency,
        duration: plan.duration,
        features: [...plan.features],
      })),
      faqs,
      advertisedMonthly,
    }),
    [plans, faqs, advertisedMonthly],
  );

  return (
    <EffectRoot component={PricingPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
