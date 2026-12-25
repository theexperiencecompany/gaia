"use client";

import { Tick02Icon } from "@icons";
import { formatWholeOrCents } from "@shared/utils/money";
import { useState } from "react";
import { LinkButton } from "@/components/shared/LinkButton";
import { signupCtaHref } from "@/features/auth/utils/signupCta";
import { HomeHeading } from "@/features/landing/components/home/HomeHeading";
import { ADVERTISED_PRO_MONTHLY } from "@/features/pricing/advertisedPrice";
import { ProPrice } from "@/features/pricing/components/ProPrice";
import { MONTHS_PER_YEAR } from "@/features/pricing/constants";
import { ENTERPRISE_CONTACT_HREF } from "@/features/pricing/enterpriseContact";
import { usePricing } from "@/features/pricing/hooks/usePricing";
import { isProPlan } from "@/features/pricing/utils/planPredicates";
import { getDailyPrice } from "@/features/pricing/utils/priceDisplay";
import { track } from "@/lib/analytics";

/** Short enough to stay on one line each, on a phone too. */
const INCLUDED = [
  "Every chat app, web and phone",
  "Works in all your apps",
  "Its own browser and computer",
  "Jobs that repeat by themselves",
  "A briefing every morning",
  "One memory, everywhere",
  "Nothing sent without your yes",
] as const;
/** Three sizes in all: the price, a title, and everything else. */
const TITLE =
  "text-[1.4rem] leading-[1.28] font-semibold tracking-[-0.018em] text-ink-strong";
const TEXT = "text-[17px] text-ink-muted";
const HALF = "p-8 sm:p-11";

/** What a month costs, paid either way; the yearly price is the live plan's. */
function Price() {
  const { plans } = usePricing();
  const [wantsYearly, setWantsYearly] = useState(false);
  const yearly = plans.find(
    (plan) => isProPlan(plan) && plan.duration === "yearly",
  );
  const { amount, currency } =
    wantsYearly && yearly
      ? {
          amount: Math.round(yearly.amount / MONTHS_PER_YEAR),
          currency: yearly.currency,
        }
      : ADVERTISED_PRO_MONTHLY;
  return (
    <ProPrice
      amount={amount}
      currency={currency}
      isYearly={wantsYearly}
      onYearlyChange={yearly && setWantsYearly}
    >
      <p className={`${TITLE} mt-8`}>
        That&apos;s {formatWholeOrCents(getDailyPrice(amount), currency)} a day,
        <br />
        weekends included.
      </p>
    </ProPrice>
  );
}

export default function PricingSection() {
  return (
    <section>
      <HomeHeading title="The cheapest hire you'll ever make" />
      <div className="mx-auto mt-14 max-w-6xl px-3 sm:px-5">
        <div className="rounded-[2.75rem] bg-panel lg:grid lg:grid-cols-2">
          <div className={`${HALF} flex flex-col items-start`}>
            <Price />
            <LinkButton
              href={signupCtaHref()}
              size="lg"
              className="mt-10 lg:mt-auto"
              onClick={() =>
                track("cta:get_started_clicked", { has_small_text: false })
              }
            >
              Get started
            </LinkButton>
          </div>
          <div className="border-line max-lg:border-t lg:border-l">
            <div className={HALF}>
              <h3 className={TITLE}>Everything GAIA does, included</h3>
              <ul className="mt-6 space-y-3.5">
                {INCLUDED.map((one) => (
                  <li
                    key={one}
                    className={`${TEXT} flex items-center gap-3 whitespace-nowrap`}
                  >
                    <Tick02Icon className="size-5 shrink-0 text-accent" />
                    {one}
                  </li>
                ))}
              </ul>
            </div>
            <div
              className={`${HALF} flex flex-wrap items-center justify-between gap-6 border-t border-line`}
            >
              <div>
                <h3 className={TITLE}>For your whole team</h3>
                <p className={`${TEXT} mt-1`}>
                  Your own cloud, SSO, audit logs
                </p>
              </div>
              <LinkButton
                href={ENTERPRISE_CONTACT_HREF}
                size="lg"
                variant="default-soft"
              >
                Talk to us
              </LinkButton>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
