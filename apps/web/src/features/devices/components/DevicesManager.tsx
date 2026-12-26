"use client";

import { Chip, Link } from "@heroui/react";
import {
  BookOpen01Icon,
  ComputerIcon,
  Delete02Icon,
  Folder01Icon,
  Link04Icon,
} from "@icons";
import { BRIDGE_UP_COMMAND } from "@shared/cards/pairing-code";
import { surfaceVariants } from "@shared/cards/surface";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import {
  BRIDGE_ADD_COMMAND,
  BRIDGE_CLI_NAME,
  DEVICE_BRIDGE_DOCS_URL,
} from "../constants";
import { useBridge } from "../hooks/useBridge";
import {
  isThisDeviceSupported,
  useDesktopPlatform,
} from "../hooks/useDesktopPlatform";
import { useDevices } from "../hooks/useDevices";
import type { Device } from "../types";
import { ThisMacCard } from "./ThisMacCard";

function DeviceRow({
  device,
  onRevoke,
  isRevoking,
}: Readonly<{
  device: Device;
  onRevoke: (id: string) => void;
  isRevoking: boolean;
}>) {
  return (
    <div className={surfaceVariants()}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <ComputerIcon className="mt-0.5 size-5 text-ink-muted" />
          <div>
            <div className="flex items-center gap-2">
              <span className="font-medium">{device.name}</span>
              <Chip
                size="sm"
                color={device.online ? "success" : "default"}
                variant="soft"
              >
                {device.online ? "Online" : "Offline"}
              </Chip>
            </div>
            <p className="text-sm text-ink-faint">
              {device.platform ?? "unknown"}
              {device.daemon_version ? ` v${device.daemon_version}` : ""}
            </p>
          </div>
        </div>
        <GaiaButton
          variant="danger-soft"
          size="sm"
          isPending={isRevoking}
          onPress={() => onRevoke(device.id)}
        >
          <Delete02Icon className="size-4" />
          Revoke
        </GaiaButton>
      </div>

      {device.servers.length > 0 && (
        <div className="mt-3 flex flex-col gap-2">
          {device.servers.map((server) => (
            <div
              key={server.integration_id}
              className={surfaceVariants({
                tone: "inset",
                size: "sm",
                className: "flex items-center gap-2 text-sm",
              })}
            >
              {server.server_key === "filesystem" ? (
                <Folder01Icon className="size-4 text-ink-muted" />
              ) : (
                <Link04Icon className="size-4 text-ink-muted" />
              )}
              <span>{server.display_name}</span>
            </div>
          ))}
        </div>
      )}

      {!device.online && (
        <div
          className={surfaceVariants({
            tone: "inset",
            size: "sm",
            className: "mt-3 flex flex-col gap-2 text-sm",
          })}
        >
          <p className="text-pretty text-ink-muted">
            This device is offline. Run{" "}
            <span className="font-mono text-ink">{BRIDGE_UP_COMMAND}</span> on
            this machine to bring it back online.
          </p>
          <Link
            href={DEVICE_BRIDGE_DOCS_URL}
            target="_blank"
            rel="noreferrer"
            className="text-xs"
          >
            <BookOpen01Icon width={14} height={14} className="mr-1" />
            Setup guide
          </Link>
        </div>
      )}
    </div>
  );
}

/** The paired CLI/other-machine devices. Excludes "This Mac" (the desktop app's
 * own device, shown as the card above) so it isn't listed twice with a Revoke
 * button that would kill the card's tunnel. */
function PairedDevices({
  showThisMac,
  excludeDeviceId,
}: Readonly<{
  showThisMac: boolean;
  excludeDeviceId: string | null;
}>) {
  const { devices, isLoading, error, refetch, revokeDevice, revokingId } =
    useDevices();
  const otherDevices = devices.filter((d) => d.id !== excludeDeviceId);

  if (isLoading) {
    return (
      <div className="flex justify-center py-10">
        <MascotSpinner />
      </div>
    );
  }

  if (error) {
    return (
      <div
        className={surfaceVariants({
          size: "lg",
          className:
            "flex flex-col items-center gap-3 text-center text-sm text-ink-muted",
        })}
      >
        <span>Couldn&apos;t load your devices.</span>
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => void refetch()}
        >
          Retry
        </GaiaButton>
      </div>
    );
  }

  if (otherDevices.length === 0) {
    // The "This Mac" card is a working device on its own, so an empty CLI list
    // beneath it needs no "install the CLI" nudge — only the pure-web view does.
    if (showThisMac) return null;
    return (
      <EmptyState
        size="card"
        pose="laptop"
        title="No devices paired yet"
        description={
          <>
            Install the <span className="font-mono">{BRIDGE_CLI_NAME}</span> CLI
            and run <span className="font-mono">{BRIDGE_ADD_COMMAND}</span> to
            connect your machine.
          </>
        }
        surface="card"
      />
    );
  }

  return (
    <>
      {otherDevices.map((device) => (
        <DeviceRow
          key={device.id}
          device={device}
          onRevoke={revokeDevice}
          isRevoking={revokingId === device.id}
        />
      ))}
    </>
  );
}

export function DevicesManager() {
  // macOS + Linux desktop for now (Windows needs a drive-aware file root); the
  // card stays hidden in the browser.
  const platform = useDesktopPlatform();
  const showThisMac = isThisDeviceSupported(platform);
  // One bridge instance owns the status; the card consumes it and the list uses
  // its deviceId to drop "this computer" from the paired rows.
  const bridge = useBridge();

  return (
    <div className="flex flex-col gap-3">
      {showThisMac && <ThisMacCard bridge={bridge} platform={platform} />}
      <PairedDevices
        showThisMac={showThisMac}
        excludeDeviceId={showThisMac ? bridge.status.deviceId : null}
      />
    </div>
  );
}
