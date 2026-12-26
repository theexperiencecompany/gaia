"use client";

import { useEffect } from "react";
import { PageGaia } from "@/components/shared/PageGaia";
import ComparisonGrid from "@/features/landing/components/sections/ComparisonGrid";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { ProDailyPriceHeading } from "@/features/pricing/components/ProDailyPriceHeading";
import { track } from "@/lib/analytics";

import type { Plan } from "../api/pricingApi";
import { FAQAccordion } from "./FAQAccordion";
import { PlanPanels } from "./PlanPanels";

const EMPTY_PLANS: Plan[] = [];

interface PricingPageProps {
  initialPlans?: Plan[];
}

export default function PricingPage({
  initialPlans = EMPTY_PLANS,
}: Readonly<PricingPageProps>) {
  useEffect(() => {
    track("subscription:page_viewed", {
      source: "landing_pricing",
    });
  }, []);

  return (
    <div className="flex w-full flex-col items-center px-3 pt-32 sm:px-6">
      <header className="mb-16 max-w-4xl px-3 text-center">
        <PageGaia pose="card" />
        <h1 className="title-page">
          <ProDailyPriceHeading afterPrice="a day to never do busywork again." />
        </h1>
        <p className="mx-auto mt-5 max-w-2xl text-balance text-lg text-ink-muted sm:text-xl">
          The cheapest hire you'll ever make, whether you're running a company
          or just trying to get through your week.
        </p>
      </header>
      <PlanPanels initialPlans={initialPlans} />
      <div className="mt-36 w-full">
        <ComparisonGrid />
      </div>
      <div className="w-full max-w-4xl px-3">
        <FAQAccordion />
      </div>
      <FinalSection />
    </div>
  );
}
