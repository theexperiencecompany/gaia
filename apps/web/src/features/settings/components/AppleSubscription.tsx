"use client";

import { Chip } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { UserSubscriptionStatus } from "@/features/pricing/api/pricingApi";
import { usePricing } from "@/features/pricing/hooks/usePricing";
import { ManageBillingButton } from "@/features/settings/components/ManageBillingButton";
import { OpenAppleSubscriptions } from "@/features/settings/components/OpenAppleSubscriptions";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { getAppleSubscriptionSummary } from "@/features/settings/utils/appleSubscription";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

interface AppleSubscriptionProps {
  status: UserSubscriptionStatus;
}

/** The plan page for someone who bought Pro in the iPhone app: Apple holds the billing, so GAIA only explains it. */
export function AppleSubscription({
  status,
}: Readonly<AppleSubscriptionProps>) {
  const { plans } = usePricing();
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);
  const summary = getAppleSubscriptionSummary(status, plans);

  return (
    <SettingsPage>
      <div
        className={surfaceVariants({
          tone: "panel",
          pad: "none",
          className: "px-5 py-4",
        })}
      >
        <div className="flex items-start justify-between">
          <div>
            <p className="text-xs font-medium text-ink-faint">Current Plan</p>
            <p className="mt-1 text-2xl font-semibold text-ink-strong">
              GAIA Pro
            </p>
          </div>
          <Chip
            color={summary.statusColor}
            variant="soft"
            size="sm"
            className="mt-1 text-xs"
          >
            {summary.statusText}
          </Chip>
        </div>
        {summary.priceLine && (
          <p className="mt-3 text-sm text-ink-muted">{summary.priceLine}</p>
        )}
        <p className="mt-3 text-sm text-ink-muted">{summary.explanation}</p>
      </div>

      <SettingsSection title="Actions">
        {summary.canManageWithApple && (
          <SettingsRow
            label="Managed by Apple"
            description="Change or cancel your plan, and see your receipts, with Apple."
          >
            <OpenAppleSubscriptions />
          </SettingsRow>
        )}
        {status.also_paying === "dodo" && (
          <SettingsRow
            label="Your web subscription"
            description="Cancel it, or see its invoices and payment method."
          >
            <ManageBillingButton />
          </SettingsRow>
        )}
        {summary.hasEnded && (
          <SettingsRow
            label="Subscribe here"
            description="Monthly and yearly Pro, side by side."
          >
            <GaiaButton
              variant="accent-soft"
              size="sm"
              onPress={() =>
                openUpgradeModal(undefined, {
                  dismissible: true,
                  source: "settings_subscription",
                })
              }
            >
              View plans
            </GaiaButton>
          </SettingsRow>
        )}
      </SettingsSection>
    </SettingsPage>
  );
}
