"use client";

import type { Plan } from "../api/pricingApi";
import { ENTERPRISE_CONTACT_HREF } from "../enterpriseContact";
import { usePlanCards } from "../hooks/usePlanCards";
import type { WebCheckoutSource } from "../types";
import { displayPlanName } from "../utils/planPredicates";
import { EnterpriseCard } from "./EnterpriseCard";
import { PricingCard } from "./PricingCard";
import { PricingCardsFallback } from "./PricingCardsFallback";

/** Every tier keeps its 3-column width, Enterprise counted as one. */
const LAYOUTS = [
  { block: "max-w-sm", columns: "sm:grid-cols-1" },
  { block: "max-w-2xl", columns: "sm:grid-cols-2" },
  { block: "max-w-5xl", columns: "sm:grid-cols-3" },
] as const;

interface PricingCardsProps {
  durationIsMonth?: boolean;
  initialPlans?: Plan[];
  /** Hide the Enterprise card: the upgrade modal and the onboarding payment
   * stage sell the one plan the viewer can buy right now, with nothing else
   * competing for the decision. */
  hideEnterprise?: boolean;
  /** Forwarded to every priced card's checkout. */
  checkoutSource?: WebCheckoutSource;
  /** Forwarded to every priced card; see PricingCard. */
  hideHeader?: boolean;
}

export function PricingCards({
  durationIsMonth = false,
  initialPlans = [],
  hideEnterprise = false,
  checkoutSource,
  hideHeader = false,
}: Readonly<PricingCardsProps>) {
  const {
    state,
    cards,
    enterprisePlan: enterprise,
  } = usePlanCards(durationIsMonth, initialPlans);
  if (state === "unsold") return null;
  if (state !== "ready")
    return (
      <PricingCardsFallback state={state} hideEnterprise={hideEnterprise} />
    );

  const enterprisePlan = hideEnterprise ? undefined : enterprise;
  const tierCount = cards.length + (enterprisePlan ? 1 : 0);
  const { block, columns } =
    LAYOUTS[Math.min(Math.max(tierCount, 1), LAYOUTS.length) - 1];
  return (
    <div className={`mx-auto w-full ${block}`}>
      <div className={`grid grid-cols-1 items-stretch gap-3 ${columns}`}>
        {cards.map(({ plan, isPro, originalPrice, planViewerState }, index) => (
          <PricingCard
            // Keyed by tier, not by plan id, so one card lives across the monthly/yearly
            // switch and its price rolls instead of a new card appearing.
            key={plan.name}
            planId={plan.dodo_product_id}
            durationIsMonth={durationIsMonth}
            features={plan.features}
            featuresHeading={
              index === 0
                ? "Includes:"
                : `Everything in ${cards[index - 1].plan.name}, plus`
            }
            description={plan.description ?? undefined}
            price={plan.amount}
            currency={plan.currency}
            originalPrice={originalPrice}
            title={displayPlanName(plan)}
            isPro={isPro}
            planViewerState={planViewerState}
            checkoutSource={checkoutSource}
            hideHeader={hideHeader}
          />
        ))}
        {enterprisePlan && (
          <EnterpriseCard
            plan={enterprisePlan}
            ctaHref={ENTERPRISE_CONTACT_HREF}
          />
        )}
      </div>
    </div>
  );
}
