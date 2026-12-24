"use client";

import { Chip, Skeleton } from "@heroui/react";
import { Tick02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  useIsSubscriptionStatusUnknown,
  useUserSubscriptionStatus,
} from "@/features/pricing/hooks/usePricing";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import {
  formatDate,
  getSubscriptionSummary,
} from "@/features/settings/utils/subscriptionSummary";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import { AppleSubscription } from "./AppleSubscription";
import { CancelSubscriptionAction } from "./CancelSubscriptionAction";
import { LapsedSubscription } from "./LapsedSubscription";
import { OpenAppleSubscriptions } from "./OpenAppleSubscriptions";
import { SubscriptionBillingSection } from "./SubscriptionBillingSection";
import { SubscriptionUpsell } from "./SubscriptionUpsell";

export function SubscriptionSettings() {
  const { data: status, refetch: refetchStatus } = useUserSubscriptionStatus();
  // True while plan status isn't yet known (cold cache / rehydrating store).
  // Gates the skeleton instead of TanStack's `isLoading`, which reports false
  // for a disabled query and would flash "No subscription" at a paying user.
  const isUnknown = useIsSubscriptionStatusUnknown();
  // Managing an existing Pro plan (monthly <-> yearly) is a different job
  // than subscribing for the first time — see the branches below.
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);

  if (isUnknown) {
    return (
      <SettingsPage>
        <SettingsSection title="Plan">
          <div className="space-y-3 px-4 py-3.5">
            <Skeleton className="h-4 w-32 rounded-lg" />
            <Skeleton className="h-4 w-64 rounded-lg" />
            <Skeleton className="h-4 w-48 rounded-lg" />
          </div>
        </SettingsSection>
      </SettingsPage>
    );
  }

  if (status?.seller === "apple") return <AppleSubscription status={status} />;

  const latest = status?.latest_subscription;

  if (!status?.is_subscribed) {
    if (!latest) {
      return (
        <SubscriptionUpsell hasEverSubscribed={status?.has_ever_subscribed} />
      );
    }

    return <LapsedSubscription latest={latest} refetchStatus={refetchStatus} />;
  }

  const plan = status.current_plan;
  const subscription = status.subscription;
  const {
    planName,
    priceFormatted,
    billingCycle,
    statusColor,
    statusText,
    cancellationScheduled,
    nextBillingLabel,
  } = getSubscriptionSummary(status);

  return (
    <SettingsPage>
      {/* Plan summary header */}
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
              {planName}
            </p>
            {plan?.description && (
              <p className="mt-0.5 text-sm text-ink-faint">
                {plan.description}
              </p>
            )}
          </div>
          <Chip
            color={statusColor}
            variant="soft"
            size="sm"
            className="mt-1 text-xs"
          >
            {statusText}
          </Chip>
        </div>
        <p className="mt-3 text-sm text-ink-muted">
          {priceFormatted}{" "}
          <span className="text-ink-ghost">/ {billingCycle}</span>
          {cancellationScheduled ? (
            <span className="ml-3 text-xs text-warning">
              Cancellation scheduled · access until{" "}
              {subscription?.next_billing_date
                ? formatDate(subscription.next_billing_date)
                : "period end"}
            </span>
          ) : (
            nextBillingLabel && (
              <span className="ml-3 text-xs text-ink-ghost">
                Next billing {nextBillingLabel}
              </span>
            )
          )}
        </p>
      </div>

      <SubscriptionBillingSection
        subscription={subscription ?? undefined}
        billingCycle={billingCycle}
        nextBillingLabel={nextBillingLabel}
      />

      {/* Plan features */}
      {plan?.features && plan.features.length > 0 && (
        <SettingsSection title="What's included">
          <div className="px-4 py-3.5">
            <ul className="space-y-2">
              {plan.features.map((feature) => (
                <li
                  key={feature}
                  className="flex items-start gap-2 text-sm text-ink-muted"
                >
                  <Tick02Icon
                    className="mt-0.5 shrink-0 text-success"
                    width={16}
                    height={16}
                  />
                  <span>{feature}</span>
                </li>
              ))}
            </ul>
          </div>
        </SettingsSection>
      )}

      {/* Actions */}
      <SettingsSection title="Actions">
        <SettingsRow
          label="Change plan"
          description="Switch between monthly and yearly billing."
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
        {status.also_paying === "apple" && (
          <SettingsRow
            label="You also pay through Apple"
            description="You only need one. Turn off renewal with Apple, or cancel this one below."
          >
            <OpenAppleSubscriptions />
          </SettingsRow>
        )}
        {subscription && !cancellationScheduled && (
          <SettingsRow
            label="Cancel subscription"
            description="You'll keep Pro until the end of your current billing period, then it won't renew."
            variant="danger"
          >
            <CancelSubscriptionAction
              subscription={subscription}
              refetchStatus={refetchStatus}
            />
          </SettingsRow>
        )}
      </SettingsSection>
    </SettingsPage>
  );
}
