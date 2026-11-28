import { Schema } from "effect";

/**
 * The plan catalogue as the pricing cards read it, plus every price figure the
 * cards show. Ported from
 * apps/web/src/features/pricing/utils/{money,priceDisplay,annualSavings,planPredicates}.ts,
 * advertisedPrice.ts, constants.ts and types.ts so the page derives the same
 * numbers the React page does from one API response.
 *
 * Only the fields the page reads are modelled. The web adapter maps the API's
 * `PlanResponse` onto this shape, so a wire field this preview does not use
 * cannot reach the view.
 */

export const PricingPlanSchema = Schema.Struct({
  name: Schema.String,
  plan_type: Schema.Literals(["free", "pro", "enterprise"]),
  description: Schema.NullOr(Schema.String),
  amount: Schema.Number,
  currency: Schema.String,
  duration: Schema.Literals(["monthly", "yearly"]),
  features: Schema.Array(Schema.String),
});

export type PricingPlan = typeof PricingPlanSchema.Type;

/** Months billed up front on an annual plan. */
const MONTHS_PER_YEAR = 12;

/** The month a "per day" price divides by: a $30 month reads as $1 a day. */
const DAYS_PER_BILLING_MONTH = 30;

const ISO_4217_DEFAULT_EXPONENT = 2;

const WELL_FORMED_CURRENCY = /^[A-Za-z]{3}$/;

const MONEY_FORMATTERS = new Map<string, Intl.NumberFormat>();

function moneyFormatter(
  code: string,
  trailingZeroDisplay: "auto" | "stripIfInteger" = "auto",
): Intl.NumberFormat {
  const key = `${code}:${trailingZeroDisplay}`;
  const cached = MONEY_FORMATTERS.get(key);
  if (cached) return cached;
  const formatter = new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: code,
    currencyDisplay: "narrowSymbol",
    trailingZeroDisplay,
  });
  MONEY_FORMATTERS.set(key, formatter);
  return formatter;
}

export function currencyExponent(code: string): number {
  if (!WELL_FORMED_CURRENCY.test(code)) return ISO_4217_DEFAULT_EXPONENT;
  return (
    moneyFormatter(code).resolvedOptions().maximumFractionDigits ??
    ISO_4217_DEFAULT_EXPONENT
  );
}

/** A minor-unit amount in the currency's major unit (3000 USD cents -> 30). */
export function toMajorUnits(amountMinor: number, currency: string): number {
  return amountMinor / 10 ** currencyExponent(currency);
}

/** A minor-unit amount, dropping the fraction when it is whole: 3000 -> "$30". */
export function formatWholeOrCents(
  amountMinor: number,
  currency: string,
): string {
  if (amountMinor === 0) return "Free";
  return moneyFormatter(currency, "stripIfInteger").format(
    toMajorUnits(amountMinor, currency),
  );
}

/** A whole major-unit figure with the currency's narrow symbol ("$30"). */
export function formatWholeMajor(
  amountMajor: number,
  currency: string,
): string {
  return amountMajor.toLocaleString("en-US", {
    style: "currency",
    currency,
    currencyDisplay: "narrowSymbol",
    maximumFractionDigits: 0,
  });
}

/** A monthly price spread over the days of a billing month, in minor units. */
export function getDailyPrice(monthlyPrice: number): number {
  return Math.round(monthlyPrice / DAYS_PER_BILLING_MONTH);
}

export function getAnnualSavingsPercent(
  fullPriceCents: number,
  discountedPriceCents: number,
): number {
  if (fullPriceCents <= 0 || discountedPriceCents <= 0) return 0;
  return Math.round((1 - discountedPriceCents / fullPriceCents) * 100);
}

export function monthsFreeFromPrices(
  fullPriceCents: number,
  discountedPriceCents: number,
): number {
  if (fullPriceCents <= 0 || discountedPriceCents <= 0) return 0;
  const savedCents = Math.max(0, fullPriceCents - discountedPriceCents);
  return Math.floor((savedCents * MONTHS_PER_YEAR) / fullPriceCents);
}

function isMonthlyTwin(candidate: PricingPlan, yearly: PricingPlan): boolean {
  if (candidate.plan_type !== yearly.plan_type) return false;
  if (candidate.duration !== "monthly") return false;
  return candidate.currency === yearly.currency;
}

function isEnterprisePlan(plan: PricingPlan): boolean {
  return plan.plan_type === "enterprise";
}

function isProPlan(plan: PricingPlan): boolean {
  return plan.plan_type === "pro";
}

/** GAIA sells one plan, so the card says "GAIA" rather than the tier's name. */
function displayPlanName(plan: PricingPlan): string {
  return isProPlan(plan) ? "GAIA" : plan.name;
}

export interface PriceDisplay {
  readonly perMonthDollars: number;
  readonly yearlyTotalDollars: number | null;
  readonly priceSubLine: string;
  readonly showSavings: boolean;
  readonly monthsFree: number;
}

function getPriceDisplay(
  price: number,
  originalPrice: number | undefined,
  durationIsMonth: boolean,
  currency: string,
): PriceDisplay {
  const isPaidTier = price > 0;
  const priceMajor = toMajorUnits(price, currency);
  const perMonthDollars =
    !durationIsMonth && isPaidTier
      ? Math.round(priceMajor / MONTHS_PER_YEAR)
      : Math.round(priceMajor);
  const yearlyTotalDollars =
    !durationIsMonth && isPaidTier ? Math.round(priceMajor) : null;
  const savePercent = originalPrice
    ? getAnnualSavingsPercent(originalPrice, price)
    : 0;
  let priceSubLine: string;
  if (price === 0) priceSubLine = "Free forever";
  else if (yearlyTotalDollars) priceSubLine = "Billed yearly";
  else priceSubLine = "Billed monthly";
  return {
    perMonthDollars,
    yearlyTotalDollars,
    priceSubLine,
    showSavings: !!yearlyTotalDollars && savePercent > 0,
    monthsFree: originalPrice ? monthsFreeFromPrices(originalPrice, price) : 0,
  };
}

/** One card the grid renders: a priced Pro row or the quoted Enterprise row. */
export interface PricedCard {
  readonly kind: "priced";
  readonly name: string;
  readonly title: string;
  readonly description: string | undefined;
  readonly features: readonly string[];
  readonly featuresHeading: string;
  readonly currency: string;
  readonly isPro: boolean;
  readonly price: PriceDisplay;
}

/**
 * A viewer's relationship to one card, from
 * apps/web/src/features/pricing/types.ts. `unknown` is a signed-in viewer
 * whose subscription status has not arrived; it is never treated as
 * "available" or a paying user could start a duplicate checkout.
 */
export type PlanViewerState =
  | "unknown"
  | "current"
  | "subscribedElsewhere"
  | "available";

export function planViewerState(input: {
  readonly isSubscriptionStatusUnknown: boolean;
  readonly isCurrentPlan: boolean;
  readonly hasActiveSubscription: boolean;
}): PlanViewerState {
  if (input.isSubscriptionStatusUnknown) return "unknown";
  if (input.isCurrentPlan && input.hasActiveSubscription) return "current";
  if (input.hasActiveSubscription) return "subscribedElsewhere";
  return "available";
}

export interface EnterpriseCard {
  readonly kind: "enterprise";
  readonly title: string;
  readonly description: string | undefined;
  readonly features: readonly string[];
}

export interface BillingView {
  /** "2 months free", or null while the two Pro rows cannot be compared. */
  readonly savingsLabel: string | null;
  readonly blockWidthClass: string;
  readonly gridColsClass: string;
  readonly cards: readonly PricingCard[];
}

export type PricingCard = PricedCard | EnterpriseCard;

function annualSavingsLabel(percent: number, monthsFree: number): string {
  if (monthsFree < 1) return `Save ${percent}%`;
  return monthsFree === 1 ? "1 month free" : `${monthsFree} months free`;
}

/** The savings chip on the Yearly tab, from the same two Pro rows React reads. */
export function billingSavingsLabel(
  plans: readonly PricingPlan[],
): string | null {
  const yearly = plans.find(
    (plan) => isProPlan(plan) && plan.duration === "yearly",
  );
  const monthly = yearly
    ? plans.find((candidate) => isMonthlyTwin(candidate, yearly))
    : undefined;
  if (!yearly || !monthly) return null;

  const fullPrice = monthly.amount * MONTHS_PER_YEAR;
  const percent = getAnnualSavingsPercent(fullPrice, yearly.amount);
  if (percent <= 0) return null;
  return annualSavingsLabel(
    percent,
    monthsFreeFromPrices(fullPrice, yearly.amount),
  );
}

/**
 * PricingCards for one billing period: the Enterprise row when the catalogue
 * has one, then the priced rows for the period sorted by amount, each with the
 * heading that builds on the tier before it.
 */
export function billingView(
  plans: readonly PricingPlan[],
  isYearly: boolean,
): BillingView {
  const enterprisePlan = plans.find(isEnterprisePlan);

  const cardPlans = plans.filter((plan) => {
    if (isEnterprisePlan(plan)) return false;
    if (plan.amount === 0) return false;
    return isYearly ? plan.duration === "yearly" : plan.duration === "monthly";
  });

  const sortedPlans = cardPlans.toSorted((a, b) => a.amount - b.amount);

  const tierCount = sortedPlans.length + (enterprisePlan ? 1 : 0);
  let blockWidthClass = "max-w-sm";
  let gridColsClass = "sm:grid-cols-1";
  if (tierCount >= 3) {
    blockWidthClass = "max-w-5xl";
    gridColsClass = "sm:grid-cols-3";
  } else if (tierCount === 2) {
    blockWidthClass = "max-w-2xl";
    gridColsClass = "sm:grid-cols-2";
  }

  const cards: PricingCard[] = sortedPlans.map((plan, index) => {
    const monthlyTwin = isYearly
      ? plans.find((candidate) => isMonthlyTwin(candidate, plan))
      : undefined;
    const originalPrice = monthlyTwin
      ? monthlyTwin.amount * MONTHS_PER_YEAR
      : undefined;

    return {
      kind: "priced",
      name: plan.name,
      title: displayPlanName(plan),
      description: plan.description ?? undefined,
      features: plan.features,
      featuresHeading:
        index === 0
          ? "Includes:"
          : `Everything in ${sortedPlans[index - 1]?.name ?? ""}, plus`,
      currency: plan.currency,
      isPro: isProPlan(plan),
      price: getPriceDisplay(
        plan.amount,
        originalPrice,
        !isYearly,
        plan.currency,
      ),
    };
  });

  if (enterprisePlan) {
    cards.push({
      kind: "enterprise",
      title: enterprisePlan.name,
      description: enterprisePlan.description ?? undefined,
      features: enterprisePlan.features,
    });
  }

  return {
    savingsLabel: billingSavingsLabel(plans),
    blockWidthClass,
    gridColsClass,
    cards,
  };
}
