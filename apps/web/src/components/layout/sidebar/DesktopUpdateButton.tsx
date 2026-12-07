"use client";

import { Tooltip } from "@heroui/react";
import { ReloadIcon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useDesktopUpdate } from "@/hooks/useDesktopUpdate";

/** "Restart to update" in the desktop sidebar header, shown once an update is downloaded. */
export function DesktopUpdateButton() {
  const { readyVersion, restart } = useDesktopUpdate();
  if (!readyVersion) return null;

  return (
    <Tooltip>
      <GaiaButton
        shape="pill"
        variant="default-soft"
        size="sm"
        className="h-7 w-fit"
        onPress={restart}
      >
        <ReloadIcon width={16} height={16} />
        Restart to update
      </GaiaButton>
      <Tooltip.Content>
        Version {readyVersion} is ready to install
      </Tooltip.Content>
    </Tooltip>
  );
}
