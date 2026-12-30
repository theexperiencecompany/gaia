"use client";

import { BriefingScheduleSettings } from "@/features/settings/components/BriefingScheduleSettings";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { clientLazy } from "@/lib/clientLazy";

// The editions grid carries its own thumbnails; load it after the schedule has painted.
const BriefingEditionsSettings = clientLazy(() =>
  import("@/features/settings/components/BriefingEditionsSettings").then(
    (m) => ({ default: m.BriefingEditionsSettings }),
  ),
);

/** Settings > Briefings: the daily brief and weekly digest, where each goes, and which editions they draw. */
export function BriefingsSettings() {
  return (
    <SettingsPage>
      <BriefingScheduleSettings />
      <BriefingEditionsSettings />
    </SettingsPage>
  );
}
