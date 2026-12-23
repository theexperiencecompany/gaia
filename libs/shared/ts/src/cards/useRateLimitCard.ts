import { usePlans } from "@card-kit/app";
import type { RateLimitCardData } from "../api/generated";
import { formatFeatureName, formatPlanName } from "../utils/formatters";
import { rateLimitResetInfo } from "../utils/rateLimitReset";

function getSubtitle(
  message: string | null,
  currentPlan: string,
  isUpgradeRequired: boolean,
  planName: string,
): string {
  if (message)
    return `${formatPlanName(currentPlan ?? "free")} plan limit reached`;
  if (isUpgradeRequired) return `Requires ${planName} plan`;
  return "Daily limit reached";
}

/** Everything the rate-limit card renders is derived from one payload. */
export function useRateLimitCard(data: RateLimitCardData) {
  const { feature, plan_required, reset_time, message, current_plan } = data;
  const plans = usePlans();
  const isUpgradeRequired = !!plan_required;
  // Nothing to upgrade to on the top tier, nor where nothing is sold.
  const showUpgradeNudge = plans.areSold && current_plan !== "pro";
  const resetInfo = rateLimitResetInfo(reset_time);
  const featureName = formatFeatureName(feature);
  const planName = formatPlanName(plan_required);
  // The footer is either an "Upgrade to X" CTA or a neutral "View Plans" link.
  // A pro user hitting a daily cap has nothing to upgrade to, so the neutral
  // link is noise — drop the whole footer for them.
  const showFooter = plans.areSold && (isUpgradeRequired || showUpgradeNudge);

  return {
    message,
    isUpgradeRequired,
    showUpgradeNudge,
    resetInfo,
    featureName,
    planName,
    showFooter,
    subtitle: getSubtitle(message, current_plan, isUpgradeRequired, planName),
    openPlans: () => plans.open("rate_limit_card"),
  };
}
