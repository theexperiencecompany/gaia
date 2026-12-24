"use client";

import { Chip } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { Subscription } from "@/features/pricing/api/pricingApi";
import { ManageBillingButton } from "@/features/settings/components/ManageBillingButton";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import {
  getStatusColor,
  getStatusText,
} from "@/features/settings/utils/subscriptionSummary";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import { CancelSubscriptionAction } from "./CancelSubscriptionAction";
import { SubscriptionBillingSection } from "./SubscriptionBillingSection";

interface LapsedSubscriptionProps {
  latest: Subscription;
  refetchStatus: () => Promise<unknown>;
}

function lapsedMessage(
  status: LapsedSubscriptionProps["latest"]["status"],
): string {
  switch (status) {
    case "on_hold":
      return "Your last payment didn't go through. Update your payment method, and GAIA picks up right where you left off.";
    case "pending":
      return "Your subscription hasn't been activated yet. Complete checkout or manage billing below.";
    case "failed":
      return "Your payment didn't go through, so this subscription is over. Subscribe again to get GAIA back.";
    default:
      return "Your subscription has ended. Your invoices and history are below.";
  }
}

/** The plan page of someone whose subscription is not paying now: on hold and fixable, or over. */
export function LapsedSubscription({
  latest,
  refetchStatus,
}: Readonly<LapsedSubscriptionProps>) {
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);
  // Only a held subscription comes back when the card is fixed; a failed one is over.
  const needsRecovery = latest.status === "on_hold";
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
            color={getStatusColor(latest.status ?? "unknown")}
            variant="soft"
            size="sm"
            className="mt-1 text-xs"
          >
            {getStatusText(latest.status ?? "unknown")}
          </Chip>
        </div>
        <p className="mt-3 text-sm text-ink-muted">
          {lapsedMessage(latest.status)}
        </p>
        {needsRecovery && (
          <div className="mt-4">
            <ManageBillingButton label="Update payment method" />
          </div>
        )}
      </div>

      <SubscriptionBillingSection
        subscription={latest}
        billingCycle="monthly"
        nextBillingLabel={null}
      />

      {needsRecovery && latest.cancel_at_next_billing_date !== true ? (
        <SettingsSection>
          <SettingsRow
            label="Cancel subscription"
            description="Your subscription will be cancelled. You can resubscribe anytime."
            variant="danger"
          >
            <CancelSubscriptionAction
              subscription={latest}
              refetchStatus={refetchStatus}
            />
          </SettingsRow>
        </SettingsSection>
      ) : (
        <SettingsSection title="Actions">
          <SettingsRow
            label="Plans"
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
        </SettingsSection>
      )}
    </SettingsPage>
  );
}
