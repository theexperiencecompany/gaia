"use client";

import { surfaceVariants } from "@shared/cards/surface";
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
      <p className="text-xs text-ink-faint">
        Connected apps are part of GAIA Pro.
      </p>
    );
  }

  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        size: "sm",
        className: "flex items-center justify-between gap-3",
      })}
    >
      <p className="text-sm text-ink-body">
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
