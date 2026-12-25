"use client";

import { Switch } from "@heroui/react";
import NumberFlow from "@number-flow/react";
import { formatWholeOrCents, toMajorUnits } from "@shared/utils/money";
import type { ReactNode } from "react";
import type { Plan } from "../api/pricingApi";
import { useAnnualSavings } from "../hooks/useAnnualSavings";

const TEXT = "text-[17px] text-ink-muted";

interface ProPriceProps {
  /** What a month comes to, in minor units. */
  amount: number;
  currency: string;
  /** What a month would have been without the offer it is sold with. */
  fullAmount?: number;
  /** The sentence under the price. */
  children: ReactNode;
  isYearly: boolean;
  /** Missing until the yearly plan is known, and with it the switch. */
  onYearlyChange?: (isYearly: boolean) => void;
  initialPlans?: Plan[];
}

/** What a month of GAIA costs, very large, with a switch to pay for a year. */
export function ProPrice({
  amount,
  currency,
  fullAmount,
  children,
  isYearly,
  onYearlyChange,
  initialPlans,
}: Readonly<ProPriceProps>) {
  const savings = useAnnualSavings({ initialPlans });
  return (
    <>
      <p className="flex items-baseline gap-3">
        {fullAmount !== undefined && (
          <s className="text-3xl text-ink-faint">
            {formatWholeOrCents(fullAmount, currency)}
          </s>
        )}
        <NumberFlow
          value={toMajorUnits(amount, currency)}
          format={{
            style: "currency",
            currency,
            currencyDisplay: "narrowSymbol",
            maximumFractionDigits: 0,
          }}
          className="-my-7 text-8xl font-semibold tracking-[-0.05em] text-ink-strong sm:text-9xl"
        />
        <span className={TEXT}>a month</span>
      </p>
      {children}
      {/* Its place is kept until the yearly price is known. */}
      <div className="mt-6 h-7">
        {onYearlyChange && (
          <Switch isSelected={isYearly} onChange={onYearlyChange}>
            <Switch.Content
              className={`${TEXT} flex items-center gap-3 whitespace-nowrap max-sm:text-[15px]`}
            >
              <Switch.Control>
                <Switch.Thumb />
              </Switch.Control>
              Pay yearly
              {savings && savings.monthsFree > 0 && (
                <>, get {savings.monthsFree} months on us</>
              )}
            </Switch.Content>
          </Switch>
        )}
      </div>
    </>
  );
}
