"use client";

import { Chip, Switch } from "@heroui/react";
import type { UserFeatureFlagResponse } from "@shared/api/generated";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { FEATURE_STAGE_LABELS } from "@/features/settings/config/featureStages";
import { useFeatureToggle } from "@/features/settings/hooks/useFeatureFlags";

interface ExperimentalFeatureRowProps {
  feature: UserFeatureFlagResponse;
}

export function ExperimentalFeatureRow({
  feature,
}: Readonly<ExperimentalFeatureRowProps>) {
  const { setEnabled, isSaving } = useFeatureToggle();

  return (
    <SettingsRow
      label={feature.label}
      description={
        <>
          {feature.description}
          {feature.unavailable_reason && (
            <span className="mt-1 block text-amber-400">
              {feature.unavailable_reason}
            </span>
          )}
        </>
      }
    >
      <div className="flex items-center gap-3">
        <Chip size="sm" variant="soft" color="warning">
          {FEATURE_STAGE_LABELS[feature.stage]}
        </Chip>
        <Switch
          size="sm"
          isSelected={feature.enabled}
          isDisabled={!feature.available || isSaving}
          onChange={(enabled) => setEnabled(feature.key, enabled)}
          aria-label={`Turn ${feature.label} ${feature.enabled ? "off" : "on"}`}
        >
          <Switch.Content>
            <Switch.Control>
              <Switch.Thumb />
            </Switch.Control>
          </Switch.Content>
        </Switch>
      </div>
    </SettingsRow>
  );
}
