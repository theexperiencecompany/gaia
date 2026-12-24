"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

interface ProRequirementProps {
  requiresUpgrade: boolean;
}

export function ProRequirement({
  requiresUpgrade,
}: Readonly<ProRequirementProps>) {
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);
  const { bills } = useDeployment();

  if (!requiresUpgrade) {
    if (!bills) return null;
    return (
      <p className="text-xs text-zinc-500">
        Connected apps are part of GAIA Pro.
      </p>
    );
  }

  return (
    <div className="flex items-center justify-between gap-3 rounded-2xl bg-zinc-900 p-3">
      <p className="text-sm text-zinc-300">
        Connected apps are part of GAIA Pro. Upgrade to connect this app.
      </p>
      <GaiaButton
        size="sm"
        variant="primary"
        className="shrink-0"
        onPress={() =>
          openUpgradeModal(undefined, {
            dismissible: true,
            source: "connected_app_consent",
          })
        }
      >
        Upgrade
      </GaiaButton>
    </div>
  );
}
