import { CheckmarkCircle02Icon, ComputerIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useBridge } from "@/features/devices/hooks/useBridge";
import {
  isThisDeviceSupported,
  thisDeviceLabel,
  useDesktopPlatform,
} from "@/features/devices/hooks/useDesktopPlatform";

export { devicesApi } from "@/features/devices/api/devicesApi";

/** One-click connect for the machine the desktop app runs on — no CLI, no code. */
function DesktopEnableCard({
  platform,
}: Readonly<{ platform: NodeJS.Platform | null }>) {
  const { status, busy, pair } = useBridge();
  const label = thisDeviceLabel(platform);
  const noun = platform === "darwin" ? "this Mac" : "this computer";

  if (status.paired && status.running) {
    return (
      <div
        className={surfaceVariants({
          tone: "inset",
          size: "sm",
          className: "flex items-start gap-2",
        })}
      >
        <CheckmarkCircle02Icon
          width={18}
          height={18}
          className="mt-0.5 shrink-0 text-success"
        />
        <p className="text-sm text-ink-body">
          {label} is connected. Ask me to run something on it, or add local
          servers in Settings &rarr; Devices.
        </p>
      </div>
    );
  }

  return (
    <div
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        className: "flex flex-col gap-2",
      })}
    >
      <div className="flex items-center gap-2">
        <ComputerIcon width={18} height={18} className="text-accent" />
        <p className="text-sm font-medium text-ink">Connect {noun}</p>
      </div>
      <p className="text-xs font-light text-ink-muted">
        Connect the machine you&apos;re on right now — one click, runs inside
        this app.
      </p>
      <GaiaButton
        size="sm"
        className="w-fit"
        isPending={busy === "pair"}
        onPress={() => void pair()}
        variant="primary"
      >
        Enable on {noun}
      </GaiaButton>
    </div>
  );
}

/** One-click setup of the computer GAIA is open on, which only its desktop app can do. */
export function useThisComputerSetup(): ReactNode {
  const platform = useDesktopPlatform();
  const bridge = useBridge();
  return bridge.available && isThisDeviceSupported(platform) ? (
    <DesktopEnableCard platform={platform} />
  ) : null;
}
