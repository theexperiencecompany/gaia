"use client";

import { Chip } from "@heroui/react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { paywallCopyFor } from "@/features/pricing/constants";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

interface SubscriptionUpsellProps {
  /** Separates the lapsed audience from the paid-only migration audience. */
  hasEverSubscribed?: boolean;
}

/** The settings plan page for someone without an active subscription. */
export function SubscriptionUpsell({
  hasEverSubscribed,
}: Readonly<SubscriptionUpsellProps>) {
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);
  const copy = paywallCopyFor({ hasEverSubscribed });

  return (
    <SettingsPage>
      {/* Plan summary header */}
      <div className="rounded-2xl bg-zinc-900/60 px-5 py-4">
        <div className="flex items-center justify-between">
          <div>
            <p className="text-xs font-medium text-zinc-500">Current Plan</p>
            <p className="mt-1 text-2xl font-semibold text-white">
              {copy.planLabel}
            </p>
          </div>
          <Chip color="warning" variant="soft" size="sm" className="text-xs">
            Inactive
          </Chip>
        </div>
        <p className="mt-1 text-sm text-zinc-500">{copy.body}</p>
      </div>

      <SettingsSection title={`${copy.cta} to GAIA Pro`}>
        <div className="px-4 py-4 space-y-3">
          <p className="text-sm text-zinc-400">
            Subscribe and you get chat, tasks GAIA does for you, priority
            support and the private Discord.
          </p>
          <GaiaButton
            className="w-full font-semibold"
            size="sm"
            onPress={() =>
              openUpgradeModal(undefined, {
                dismissible: true,
                source: "settings_upsell",
              })
            }
            variant="primary"
          >
            View plans
          </GaiaButton>
        </div>
      </SettingsSection>
    </SettingsPage>
  );
}
