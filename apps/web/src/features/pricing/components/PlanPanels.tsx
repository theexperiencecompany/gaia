"use client";

import { Tick02Icon } from "@icons";
import { formatWholeOrCents } from "@shared/utils/money";
import Image from "next/image";
import { useEffect, useState } from "react";
import { LinkButton } from "@/components/shared/LinkButton";
import { track } from "@/lib/analytics";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import type { Plan } from "../api/pricingApi";
import {
  ENTERPRISE_CTA_COPY,
  ENTERPRISE_PRICE_SUB_LINE,
  MONTHS_PER_YEAR,
} from "../constants";
import { ENTERPRISE_CONTACT_HREF } from "../enterpriseContact";
import { type PlanCard, usePlanCards } from "../hooks/usePlanCards";
import { displayPlanName } from "../utils/planPredicates";
import { getOfferPrice } from "../utils/priceDisplay";
import { PlanFeature } from "./PlanFeature";
import { PricingCardCta } from "./PricingCardCta";
import { PricingCardsFallback } from "./PricingCardsFallback";
import { ProPrice } from "./ProPrice";

const PANEL = "rounded-[2.75rem] bg-panel";
const HALF = "p-8 sm:p-11";
const TITLE =
  "text-[1.4rem] leading-[1.28] font-semibold tracking-[-0.018em] text-ink-faint";

function Features({
  features,
  isWide = false,
}: Readonly<{ features?: string[]; isWide?: boolean }>) {
  return (
    <ul
      className={`grid gap-x-8 gap-y-3.5 text-[17px] ${isWide ? "sm:grid-cols-2" : ""}`}
    >
      {features?.map((feature) => (
        <li key={feature} className="flex items-start gap-3">
          <Tick02Icon className="mt-0.5 size-5 shrink-0 text-accent" />
          <PlanFeature feature={feature} />
        </li>
      ))}
    </ul>
  );
}

interface ProPanelProps {
  card: PlanCard;
  isYearly: boolean;
  onYearlyChange: (isYearly: boolean) => void;
  initialPlans: Plan[];
}

function ProPanel({
  card: { plan, planViewerState },
  isYearly,
  onYearlyChange,
  initialPlans,
}: Readonly<ProPanelProps>) {
  const { amount: price, currency, dodo_product_id: planId } = plan;
  // An offer that names a percentage rides along to checkout, so the price shows it.
  const discount = useUpgradeModalStore(
    ({ offer }) => offer?.discountPercent ?? null,
  );
  useEffect(() => {
    track("subscription:plan_viewed", {
      plan_id: planId,
      price,
      is_monthly: !isYearly,
      source: undefined,
    });
  }, [planId, price, isYearly]);

  const months = isYearly ? MONTHS_PER_YEAR : 1;
  const due = discount ? getOfferPrice(price, discount) : price;
  return (
    <div className={`${PANEL} lg:grid lg:grid-cols-2`}>
      <div className={`${HALF} flex flex-col items-start`}>
        <h2 className={`${TITLE} mb-10`}>
          <span className="text-ink-strong">{displayPlanName(plan)}.</span>{" "}
          {plan.description}
        </h2>
        <ProPrice
          amount={Math.round(due / months)}
          fullAmount={discount ? Math.round(price / months) : undefined}
          currency={currency}
          isYearly={isYearly}
          onYearlyChange={onYearlyChange}
          initialPlans={initialPlans}
        >
          <p className="mt-6 text-[17px] text-ink-muted">
            {isYearly
              ? `Billed yearly, ${formatWholeOrCents(due, currency)}`
              : "Billed monthly"}
          </p>
        </ProPrice>
        <PricingCardCta
          className="w-full max-w-64 pt-10 lg:mt-auto"
          price={price}
          durationIsMonth={!isYearly}
          planId={planId}
          planViewerState={planViewerState}
        />
      </div>
      <div className={`${HALF} border-line max-lg:border-t lg:border-l`}>
        <h3 className={`${TITLE} mb-6`}>
          <span className="text-ink-strong">Includes</span>
        </h3>
        <Features features={plan.features} />
      </div>
    </div>
  );
}

function EnterprisePanel({ plan }: Readonly<{ plan: Plan }>) {
  return (
    <div className={`${PANEL} ${HALF} flex flex-col items-start`}>
      <h2 className={TITLE}>
        <span className="text-ink-strong">{plan.name}.</span> {plan.description}{" "}
        Custom. {ENTERPRISE_PRICE_SUB_LINE}.
      </h2>
      <div className="my-9">
        <Features features={plan.features} isWide />
      </div>
      <LinkButton
        href={ENTERPRISE_CONTACT_HREF}
        variant="default-soft"
        className="mt-auto"
      >
        {ENTERPRISE_CTA_COPY}
      </LinkButton>
    </div>
  );
}

function SelfHostPanel() {
  return (
    <div
      className={`${PANEL} ${HALF} relative flex min-h-80 flex-col items-start overflow-hidden`}
    >
      <h2 className={TITLE}>
        <span className="text-ink-strong">Run it yourself.</span> All of the
        code is public.
      </h2>
      <Image
        src="/images/gaia/laptop.webp"
        alt=""
        width={420}
        height={420}
        className="absolute -right-3 -bottom-6 w-52"
      />
      <LinkButton
        href="/open-source-ai-assistant"
        variant="default-soft"
        className="mt-auto"
      >
        Self-host GAIA
      </LinkButton>
    </div>
  );
}

/** Everything the pricing page sells: Pro across the page, then Enterprise beside self-hosting. */
export function PlanPanels({
  initialPlans,
}: Readonly<{ initialPlans: Plan[] }>) {
  const [isYearly, setIsYearly] = useState(false);
  const { state, cards, enterprisePlan } = usePlanCards(
    !isYearly,
    initialPlans,
  );
  if (state === "unsold") return null;
  if (state !== "ready")
    return <PricingCardsFallback state={state} hideEnterprise={false} />;
  return (
    <div className="grid w-full max-w-6xl gap-4">
      {cards.map((card) => (
        <ProPanel
          // One panel across the switch, so its price rolls.
          key={card.plan.name}
          card={card}
          isYearly={isYearly}
          onYearlyChange={setIsYearly}
          initialPlans={initialPlans}
        />
      ))}
      <div className="grid gap-4 lg:grid-cols-[1.55fr_1fr]">
        {enterprisePlan && <EnterprisePanel plan={enterprisePlan} />}
        <SelfHostPanel />
      </div>
    </div>
  );
}
