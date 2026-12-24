"use client";

import { Alert01Icon, CheckmarkBadge01Icon, Timer02Icon } from "@icons";
import type { RateLimitCardData } from "@shared/api/generated";
import { formatPlanName, rateLimitResetInfo } from "@shared/utils";
import type { ReactNode } from "react";
import { toast } from "@/lib/toast";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

interface ToastConfig {
  duration: number;
  icon: ReactNode;
  action?: {
    label: string;
    onClick: () => void;
  };
}

type RateLimitToastProps = Partial<
  Pick<
    RateLimitCardData,
    "feature" | "message" | "plan_required" | "reset_time"
  >
> & {
  title?: string;
  showUpgradeButton?: boolean;
};

const MINUTES_PER_DAY = 24 * 60;

function minutesUntil(resetTime: string): number {
  return Math.ceil((new Date(resetTime).getTime() - Date.now()) / (1000 * 60));
}

function resetsIn(resetTime: string): string {
  return `${rateLimitResetInfo(resetTime)?.label}.`;
}

function buildRateLimitMessage({
  isUpgradeRequired,
  feature,
  planName,
  resetTime,
}: {
  isUpgradeRequired: boolean;
  feature?: string;
  planName?: string;
  resetTime?: string | null;
}): string {
  if (isUpgradeRequired) {
    return `${feature || "This feature"} is only available in the ${planName} plan. Upgrade to continue using it.`;
  }
  if (resetTime) {
    return `Rate limit exceeded. ${resetsIn(resetTime)}`;
  }
  return "You've exceeded the rate limit. Please upgrade for higher limits.";
}

export const showRateLimitToast = ({
  title = "Rate Limit Reached",
  message,
  showUpgradeButton = true,
  reset_time: resetTime,
  feature,
  plan_required: planRequired,
}: RateLimitToastProps = {}) => {
  // Determine the appropriate icon and styling based on error type
  const isUpgradeRequired = Boolean(planRequired && showUpgradeButton);
  let Icon = Alert01Icon;
  if (isUpgradeRequired) Icon = CheckmarkBadge01Icon;
  else if (resetTime) Icon = Timer02Icon;

  const planName = planRequired ? formatPlanName(planRequired) : undefined;

  // A multi-day pause names its reset day in the server's own message; a same-day
  // one gets the countdown here, which only the client can phrase.
  if (!message) {
    message = buildRateLimitMessage({
      isUpgradeRequired,
      feature,
      planName,
      resetTime,
    });
  } else if (
    resetTime &&
    !isUpgradeRequired &&
    minutesUntil(resetTime) <= MINUTES_PER_DAY
  ) {
    message = `${message} ${resetsIn(resetTime)}`;
  }

  const toastConfig: ToastConfig = {
    duration: isUpgradeRequired ? 10000 : 8000, // Longer duration for upgrade prompts
    icon: (
      <Icon
        className={isUpgradeRequired ? "text-yellow-500" : "text-red-500"}
        size={20}
      />
    ),
  };

  // Add upgrade action if needed
  if (showUpgradeButton) {
    toastConfig.action = {
      label: isUpgradeRequired ? `Upgrade to ${planName}` : "Upgrade Now",
      onClick: () =>
        useUpgradeModalStore.getState().openModal(undefined, {
          dismissible: true,
          source: "rate_limit_toast",
        }),
    };
  }

  toast.error(`${title}: ${message}`, toastConfig);
};

// Specific toast functions for different scenarios
export const showFeatureRestrictedToast = (
  feature: string,
  planRequired: string,
) => {
  showRateLimitToast({
    title: "Feature Restricted",
    feature,
    plan_required: planRequired,
    showUpgradeButton: true,
  });
};

export const showTokenLimitToast = (feature: string, planRequired?: string) => {
  showRateLimitToast({
    title: "Token Limit Exceeded",
    message: planRequired
      ? `${feature} token limit exceeded. Upgrade to ${formatPlanName(planRequired)} for higher token limits.`
      : `${feature} token limit exceeded. Please wait or upgrade for higher limits.`,
    plan_required: planRequired,
    showUpgradeButton: !!planRequired,
  });
};
